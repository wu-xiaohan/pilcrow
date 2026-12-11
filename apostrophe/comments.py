# SPDX-License-Identifier: GPL-3.0-only
# fork change: review comments (ported from Pilcrow for macOS).
"""The comments sidebar and its controller.

`CommentsController` is the per-window owner of the document's comments: it
keeps each comment anchored as the text changes, highlights commented text,
applies suggestions through the buffer (so Ctrl+Z undoes them), keeps the
JSON sidecar in sync (picking up comments another tool, e.g. Claude, writes
while the document is open) and runs Ask Claude.

`CommentsSidebar` is the panel on the right: who you're commenting as, a
composer for the current selection (or, with nothing selected, the whole
document), the threads with one-click Accept for suggestions, and a way to
hand the document to Claude for review.
"""

import logging
import os
import re
import time
from datetime import datetime, timezone
from gettext import gettext as _
from typing import Dict, List, Optional

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Pango', '1.0')
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from apostrophe import comments_model as model
from apostrophe.comments_claude import (WHOLE_DOCUMENT_LIMIT, AskMessage, ClaudeAsk,
                                        ClaudeRun, review_prompt)
from apostrophe.comments_model import CommentReply, DocComment
from apostrophe.helpers import user_action
from apostrophe.settings import Settings

LOGGER = logging.getLogger('apostrophe')

TAG = "pilcrow-comment"
TAG_ACTIVE = "pilcrow-comment-active"


class CommentsController(GObject.Object):
    __gtype_name__ = "ApostropheCommentsController"

    __gsignals__ = {
        # the comment list, anchors, Claude jobs or load error changed
        'changed': (GObject.SignalFlags.RUN_LAST, None, ()),
        # the editor selection changed (composer)
        'selection-changed': (GObject.SignalFlags.RUN_LAST, None, ()),
        # the active comment changed
        'active-changed': (GObject.SignalFlags.RUN_LAST, None, ()),
        # the sidebar should focus its composer
        'composer-requested': (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    open_count = GObject.Property(type=int, default=0)

    def __init__(self, textview):
        super().__init__()
        self.settings = Settings.new()
        self.textview = textview
        self.buffer = textview.get_buffer()

        self.comments: List[DocComment] = []
        self.ranges: Dict[str, model.Range] = {}
        self.order: List[str] = []
        self.load_error: Optional[str] = None
        self.active_id: Optional[str] = None
        self.selection: model.Range = (0, 0)
        self.selected_text = ""
        self.claude_started: Dict[str, float] = {}
        self.claude_errors: Dict[str, str] = {}

        self.unsaveable = False   # see begin()
        self._is_open = False
        self._showing_resolved = False
        self._path: Optional[str] = None
        self._text: Optional[str] = None      # tracked only while there are comments
        self._last_pos: Dict[str, int] = {}   # hint for re-finding lost anchors
        self._base: List[DocComment] = []
        self._last_synced: Optional[bytes] = None
        self._last_stamp = None
        self._deleted: Dict[str, str] = {}   # id → model.tombstone()
        self._save_owed = False               # a save was skipped (broken file)
        self._saved_text: Optional[str] = None   # the document as last loaded/saved
        self._written: Dict[str, tuple] = {}  # id → (quote, prefix, suffix) on disk
        self._edit_span: Optional[model.Range] = None   # edited since the last settle
        self._save_id = None
        self._poll_id = None
        self._settle_id = None
        self._selection_id = None
        self._runs: Dict[str, ClaudeRun] = {}

        table = self.buffer.get_tag_table()
        self.tag = self.buffer.create_tag(TAG, background_rgba=_rgba("rgba(240, 190, 40, 0.22)"))
        self.tag_active = self.buffer.create_tag(TAG_ACTIVE, background_rgba=_rgba("rgba(240, 190, 40, 0.48)"))
        self.tag.set_priority(table.get_size() - 1)
        self.tag_active.set_priority(table.get_size() - 1)

        self.buffer.connect("changed", self._on_buffer_changed)
        self.buffer.connect("mark-set", self._on_mark_set)

    # ------------------------------------------------------------------
    # Properties

    @GObject.Property(type=bool, default=False)
    def is_open(self):
        return self._is_open

    @is_open.setter
    def is_open(self, value):
        if value != self._is_open:
            self._is_open = value
            self.apply_highlights()

    @GObject.Property(type=bool, default=False)
    def showing_resolved(self):
        return self._showing_resolved

    @showing_resolved.setter
    def showing_resolved(self, value):
        if value != self._showing_resolved:
            self._showing_resolved = value
            self.apply_highlights()
            self.emit("changed")

    @property
    def path(self) -> Optional[str]:
        return self._path

    @property
    def sidecar(self) -> Optional[str]:
        return model.sidecar_path(self._path) if self._path else None

    @property
    def author_name(self) -> str:
        name = self.settings.get_string("comment-author").strip()
        return name or _("Anonymous")

    def comment(self, cid) -> Optional[DocComment]:
        return next((c for c in self.comments if c.id == cid), None)

    def is_anchored(self, cid) -> bool:
        return cid in self.ranges

    def is_claude_working(self, cid) -> bool:
        return cid in self.claude_started

    # ------------------------------------------------------------------
    # Document lifecycle

    def begin(self, path: Optional[str], new_content: bool, unsaveable: bool = False):
        """Call after a document is loaded (`new_content`=True: its text replaced
        the buffer) or saved under a path (False). Untitled documents have no
        path; their comments live in memory until the first save.
        `unsaveable`: the document has a file but no local path (a remote
        file GVFS can't map), so its comments can't be saved at all."""
        if unsaveable != self.unsaveable:
            self.unsaveable = unsaveable
            self.emit("changed")
        if path == self._path:
            self._saved_text = self._buffer_text() if path else None
            if new_content:
                # Reloaded from disk (unsaved edits discarded): anchor every
                # comment to the saved text again, as the sidecar has it.
                for c in self.comments:
                    if c.id in self._written:
                        c.quote, c.prefix, c.suffix = self._written[c.id]
                self.ranges = {}
                self._text = None
                self._reanchor()
            elif path:
                # Saved: the sidecar's anchors can now follow the editor.
                self._save_now()
            self._start_polling()
            return

        previous = self._path
        self._stop_polling()
        if new_content:
            # A different document: drop this one's comments (writing them
            # first). The buffer already holds the new text, so the old
            # ranges mean nothing now; keep the saved prefix/suffix as they are.
            self.ranges = {}
            self.end()
            self._reset()
            self._path = path
            self._saved_text = self._buffer_text() if path else None
            self._check_disk()
            self._reanchor()
        else:
            # First save of an untitled document, or Save As: this document
            # replaced whatever was at `path`, so its comments replace that
            # file's sidecar (an empty list removes it) rather than merging.
            self._path = path
            self._saved_text = self._buffer_text() if path else None
            self.load_error = None
            self._base = []
            self._written = {}
            self._deleted = {}
            if path:
                sidecar = model.sidecar_path(path)
                self._last_synced = _read(sidecar)
                self._last_stamp = _stamp(sidecar)
                self._save_now()
            LOGGER.debug("comments moved from %s to %s", previous, path)
        self._start_polling()
        self._publish()

    def new_document(self):
        self.ranges = {}   # the buffer was already cleared
        self.end()
        self._reset()
        self._path = None
        self._saved_text = None
        self._publish()

    def end(self):
        """Writes pending changes, stops watching, stops Claude answers."""
        for cid in list(self._runs):
            self.cancel_claude(cid)
        if self._save_id or self._save_owed:
            self._save_now()
        self._stop_polling()

    def _reset(self):
        self.comments = []
        self.ranges = {}
        self._last_pos = {}
        self._base = []
        self._deleted = {}
        self._save_owed = False
        self._written = {}
        self._edit_span = None
        self._last_synced = None
        self._last_stamp = None
        self.load_error = None
        self.active_id = None
        self.claude_errors = {}
        self._text = None

    # ------------------------------------------------------------------
    # Buffer events

    def _buffer_text(self) -> str:
        start, end = self.buffer.get_bounds()
        return self.buffer.get_text(start, end, True)

    def _on_buffer_changed(self, *_):
        if not self.comments:
            self._text = None
            return
        new = self._buffer_text()
        old = self._text
        self._text = new
        if old is None or old == new:
            self._schedule_settle()
            return
        change = model.text_change(old, new)
        if change is not None:
            span = (change.location, change.location + change.new_length)
            if self._edit_span is not None:
                moved = model.map_range(self._edit_span, change, keep_empty=True)
                if moved is not None:
                    span = (min(span[0], moved[0]), max(span[1], moved[1]))
            self._edit_span = span
        for c in self.comments:
            r = self.ranges.get(c.id)
            if r is None or change is None:
                continue
            mapped = model.map_range(r, change, keep_empty=True)
            if mapped is None:
                self._last_pos[c.id] = change.location
                del self.ranges[c.id]
            else:
                self.ranges[c.id] = mapped
        self._schedule_settle()

    def _schedule_settle(self):
        # GTK replaces a selection as a delete then an insert; settle once the
        # whole edit is done.
        if self._settle_id is None:
            self._settle_id = GLib.idle_add(self._settle)

    def _settle(self):
        self._settle_id = None
        text = self._text if self._text is not None else self._buffer_text()
        self._text = text if self.comments else None
        span, self._edit_span = self._edit_span, None
        dirty = False
        for c in self.comments:
            r = self.ranges.get(c.id)
            if r is not None and (r[1] <= r[0] or r[1] > len(text)):
                self._last_pos[c.id] = r[0]
                del self.ranges[c.id]
                r = None
            if r is None and c.quote and span is not None:
                # Deleted text came back (undo, paste): it can only reappear
                # where the text just changed, so search only around there.
                pad = len(c.quote) + 64
                lo, hi = max(0, span[0] - pad), min(len(text), span[1] + pad)
                found = model.resolve(c.quote, c.prefix, c.suffix, text[lo:hi],
                                      near=self._last_pos.get(c.id, lo) - lo, fuzzy=False,
                                      require_context=True)
                if found is not None and found[0] + lo <= span[1] and found[1] + lo >= span[0]:
                    r = (found[0] + lo, found[1] + lo)
                    self.ranges[c.id] = r
            if r is not None:
                quote = text[r[0]:r[1]]
                if quote != c.quote:
                    c.quote = quote
                    dirty = True
        if dirty:
            self._schedule_save()
        self._publish()
        return False

    def _on_mark_set(self, _buffer, _iter, mark):
        if mark is self.buffer.get_insert() or mark is self.buffer.get_selection_bound():
            if self._selection_id is None:
                self._selection_id = GLib.idle_add(self._update_selection)

    def _update_selection(self):
        self._selection_id = None
        bounds = self.buffer.get_selection_bounds()
        if bounds:
            s, e = bounds
            sel = (s.get_offset(), e.get_offset())
            selected = self.buffer.get_text(s, e, True)
        else:
            offset = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()
            sel = (offset, offset)
            selected = ""
        self.selection = sel
        if selected != self.selected_text:
            self.selected_text = selected
            self.emit("selection-changed")
        if sel[0] == sel[1] and self.comments:
            # A caret inside commented text activates that comment.
            hit = None
            for cid in self.order:
                r = self.ranges.get(cid)
                c = self.comment(cid)
                if r and c and c.resolved == self._showing_resolved and r[0] <= sel[0] <= r[1]:
                    hit = cid
                    break
            if hit != self.active_id:
                self.set_active(hit)
        return False

    # ------------------------------------------------------------------
    # Actions

    def request_composer(self):
        """Add Comment: selects the word at the caret if nothing is selected."""
        if not self.buffer.get_has_selection():
            it = self.buffer.get_iter_at_mark(self.buffer.get_insert())
            if it.inside_word() or it.ends_word():
                start, end = it.copy(), it.copy()
                if not start.starts_word():
                    start.backward_word_start()
                if not end.ends_word():
                    end.forward_word_end()
                self.buffer.select_range(start, end)
        self._update_selection()
        self.props.is_open = True
        self.emit("composer-requested")

    def request_composer_from_preview(self, selection: Optional[dict]) -> bool:
        """Add Comment on text selected in the rendered preview: selects the
        matching passage of the source, then opens the composer on it.
        Returns False when the passage can't be found in the source."""
        if not selection:
            return False
        r = model.source_range(selection.get("text", ""), selection.get("before", ""),
                               float(selection.get("fraction") or 0), self._buffer_text())
        if r is None:
            LOGGER.debug("comments: preview selection not found in the source")
            return False
        self.buffer.select_range(self.buffer.get_iter_at_offset(r[0]),
                                 self.buffer.get_iter_at_offset(r[1]))
        self.request_composer()
        return True

    def add_comment(self, body: str, suggestion: Optional[str] = None) -> Optional[str]:
        """With text selected, comments on that passage; with nothing
        selected, on the whole document (and takes no suggestion)."""
        self._update_selection()
        body = body.strip()
        s, e = self.selection
        if s == e:
            if not body:
                return None
            c = DocComment(author=self.author_name, quote="", body=body)
            self.comments.append(c)
        else:
            if not body and suggestion is None:
                return None
            text = self._buffer_text()
            if e > len(text):
                return None
            prefix, suffix = model.context((s, e), text)
            c = DocComment(author=self.author_name, quote=text[s:e], prefix=prefix,
                           suffix=suffix, body=body, suggestion=suggestion)
            self.comments.append(c)
            self.ranges[c.id] = (s, e)
            self._text = text
            # Collapse the selection to its end so the composer resets.
            self.buffer.place_cursor(self.buffer.get_iter_at_offset(e))
        self._schedule_save()
        self._publish()
        self.set_active(c.id)
        return c.id

    def reply(self, cid, body: str, suggestion: Optional[str] = None):
        c = self.comment(cid)
        body = body.strip()
        if c is None or (not body and suggestion is None):
            return
        c.replies.append(CommentReply(author=self.author_name, body=body, suggestion=suggestion))
        self._schedule_save()
        self.emit("changed")

    def accept(self, cid, reply_id=None):
        """Replaces the quoted text with a suggestion (the comment's own or a
        reply's) and resolves the thread. Undoable with Ctrl+Z."""
        c = self.comment(cid)
        r = self.ranges.get(cid)
        if c is None or r is None:
            return
        suggestion = c.suggestion
        if reply_id:
            reply = next((x for x in c.replies if x.id == reply_id), None)
            suggestion = reply.suggestion if reply else None
        if suggestion is None:
            return
        c.resolved = True
        start = self.buffer.get_iter_at_offset(r[0])
        end = self.buffer.get_iter_at_offset(r[1])
        paste = self.buffer.props.paste_ongoing if hasattr(self.buffer.props, "paste_ongoing") else None
        with _no_hemingway(self.buffer), user_action(self.buffer):
            if paste is not None:
                self.buffer.props.paste_ongoing = True   # no auto-pairing of brackets
            self.buffer.delete(start, end)
            self.buffer.insert(start, suggestion)
            if paste is not None:
                self.buffer.props.paste_ongoing = paste
        self._schedule_save()
        self._publish()

    def set_resolved(self, cid, resolved: bool):
        c = self.comment(cid)
        if c is None or c.resolved == resolved:
            return
        c.resolved = resolved
        self._schedule_save()
        self._publish()

    def delete(self, cid):
        c = self.comment(cid)
        if c is None:
            return
        self.cancel_claude(cid)
        self._deleted[cid] = model.tombstone(c)
        self._deleted.update((r.id, model.tombstone(r)) for r in c.replies)
        self.comments.remove(c)
        self.ranges.pop(cid, None)
        if self.active_id == cid:
            self.active_id = None
        self._schedule_save()
        self._publish()

    def delete_reply(self, cid, reply_id):
        c = self.comment(cid)
        if c is None:
            return
        for r in c.replies:
            if r.id == reply_id:
                self._deleted[reply_id] = model.tombstone(r)
        c.replies = [r for r in c.replies if r.id != reply_id]
        self._schedule_save()
        self.emit("changed")

    def reveal(self, cid):
        """Makes `cid` active and scrolls the editor to its text."""
        self.set_active(cid)
        r = self.ranges.get(cid)
        if r is None:
            return
        mark = self.buffer.create_mark(None, self.buffer.get_iter_at_offset(r[0]), True)
        self.textview.scroll_to_mark(mark, 0.1, True, 0.0, 0.4)
        self.buffer.delete_mark(mark)

    def set_active(self, cid):
        if cid == self.active_id:
            return
        self.active_id = cid
        self.apply_highlights()
        self.emit("active-changed")

    def flush(self):
        self._save_now()

    # ------------------------------------------------------------------
    # Claude

    def ask_claude(self, cid):
        c = self.comment(cid)
        if c is None or cid in self._runs:
            return
        self.claude_errors.pop(cid, None)
        ask = self._claude_ask(c)
        directory = os.path.dirname(self._path) if self._path else GLib.get_tmp_dir()
        self.claude_started[cid] = time.monotonic()
        self._runs[cid] = ClaudeRun(ask, directory,
                                    lambda answer, error: self._finish_claude(cid, answer, error),
                                    self.settings.get_string("claude-cli-path"))
        self.emit("changed")

    def cancel_claude(self, cid):
        run = self._runs.pop(cid, None)
        if run:
            run.cancel()
        if self.claude_started.pop(cid, None) is not None:
            self.emit("changed")

    def dismiss_claude_error(self, cid):
        if self.claude_errors.pop(cid, None) is not None:
            self.emit("changed")

    def _finish_claude(self, cid, answer, error):
        if self._runs.pop(cid, None) is None:
            return   # cancelled meanwhile
        self.claude_started.pop(cid, None)
        c = self.comment(cid)
        if error:
            self.claude_errors[cid] = error
        elif c is not None:
            suggestion = answer.suggestion
            if not c.quote or suggestion == c.quote:
                suggestion = None
            c.replies.append(CommentReply(author="Claude", body=answer.reply_body,
                                          suggestion=suggestion))
            self._schedule_save()
        self.emit("changed")
        if c is not None and not error:
            self.set_active(cid)

    def _claude_ask(self, c: DocComment) -> ClaudeAsk:
        thread = [AskMessage(c.author, c.body, c.suggestion)]
        thread += [AskMessage(r.author, r.body, r.suggestion) for r in c.replies]
        return ClaudeAsk(self._path, c.quote, self._surroundings(c), thread)

    def _surroundings(self, c: DocComment) -> str:
        """About ±700 characters around the passage (whole lines), with the
        passage marked ⟦like this⟧. For a whole-document comment, the
        editor's current text, which may be newer than the saved file."""
        text = self._buffer_text()
        if not text:
            return ""
        if not c.quote:
            if len(text) <= WHOLE_DOCUMENT_LIMIT:
                return text
            cut = text.find("\n", WHOLE_DOCUMENT_LIMIT)
            cut = len(text) if cut < 0 else cut + 1
            return text[:cut] + "\n\n[The document is cut off here; the rest isn't included.]"
        r = self.ranges.get(c.id)
        if r is None or r[1] > len(text):
            return ""
        start = text.rfind("\n", 0, max(0, r[0] - 700)) + 1 if r[0] > 700 else 0
        end_probe = min(len(text), r[1] + 700)
        newline = text.find("\n", end_probe)
        end = len(text) if newline < 0 or end_probe == len(text) else newline + 1
        return (text[start:r[0]] + "⟦" + text[r[0]:r[1]] + "⟧" + text[r[1]:end]).strip()

    def review_prompt(self, kind: str) -> Optional[str]:
        if not self._path:
            return None
        self.flush()
        return review_prompt(kind, self._path, self.sidecar)

    # ------------------------------------------------------------------
    # Highlights and anchors

    def apply_highlights(self):
        start, end = self.buffer.get_bounds()
        self.buffer.remove_tag(self.tag, start, end)
        self.buffer.remove_tag(self.tag_active, start, end)
        if not self._is_open:
            return
        length = self.buffer.get_char_count()
        for c in self.comments:
            r = self.ranges.get(c.id)
            if r is None or c.resolved != self._showing_resolved or r[1] > length:
                continue
            tag = self.tag_active if c.id == self.active_id else self.tag
            self.buffer.apply_tag(tag, self.buffer.get_iter_at_offset(r[0]),
                                  self.buffer.get_iter_at_offset(r[1]))

    def _reanchor(self):
        """Finds ranges for comments that don't have one (new from disk)."""
        if not self.comments:
            self._publish()
            return
        text = self._buffer_text()
        self._text = text
        for c in self.comments:
            r = self.ranges.get(c.id)
            if r is not None and r[1] <= len(text) and r[1] > r[0]:
                continue
            self.ranges.pop(c.id, None)
            found = model.resolve(c.quote, c.prefix, c.suffix, text)
            if found is not None:
                self.ranges[c.id] = found
        self._publish()

    def _publish(self):
        live = {c.id for c in self.comments}
        self.ranges = {k: v for k, v in self.ranges.items() if k in live}
        self.order = model.ids_by_position(self.comments, self.ranges)
        count = sum(1 for c in self.comments if not c.resolved)
        if count != self.open_count:
            self.open_count = count
        self.apply_highlights()
        self.emit("changed")

    # ------------------------------------------------------------------
    # Persistence

    def _schedule_save(self):
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(400, self._save_now)

    def _save_now(self):
        if self._save_id:
            GLib.source_remove(self._save_id)
            self._save_id = None
        path = self.sidecar
        if not path:
            return False
        if self.load_error:
            self._save_owed = True   # written once the file is fixed or deleted
            return False

        # Someone else wrote the file since we last synced: merge first.
        data = _read(path)
        if data is not None and data != self._last_synced:
            self._apply(data)
            if self.load_error:
                return False

        self._refresh_contexts()
        if not self.comments:
            if self._last_synced is not None and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
            self._last_synced = None
            self._last_stamp = None
            self._base = []
            return False
        self._save_owed = False
        written = self._for_disk()
        data = model.encode(written, model.about_text(os.path.basename(self._path)))
        if data == self._last_synced:
            return False
        try:
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
            self._last_synced = data
            self._last_stamp = _stamp(path)
            self._base = written
            self._remember_anchors(written)
        except OSError as error:
            LOGGER.warning("couldn't write comments to %s: %s", path, error)
        return False

    def _remember_anchors(self, comments: List[DocComment]):
        self._written = {c.id: (c.quote, c.prefix, c.suffix) for c in comments}

    def _for_disk(self) -> List[DocComment]:
        """The comments as the sidecar should hold them: anchored to the
        document as saved, not to unsaved edits, so discarding those edits
        (or reloading) doesn't strand the comments. A passage that was itself
        edited keeps the anchor last written; a new comment on unsaved text
        is written as it is."""
        out = model.clone(self.comments)
        saved = self._saved_text
        current = self._buffer_text()
        if saved is None or saved == current:
            return out
        change = model.text_change(saved, current)
        changed_from, changed_to = change.location, change.location + change.new_length
        for c in out:
            r = self.ranges.get(c.id)
            back = None
            if r is not None and r[1] <= len(current):
                if r[1] <= changed_from:
                    back = r
                elif r[0] >= changed_to:
                    back = (r[0] - change.delta, r[1] - change.delta)
            if back is not None:
                c.quote = saved[back[0]:back[1]]
                c.prefix, c.suffix = model.context(back, saved)
            elif c.id in self._written:
                c.quote, c.prefix, c.suffix = self._written[c.id]
        return out

    def _refresh_contexts(self):
        """Refreshes each anchored comment's prefix/suffix before saving."""
        if not self.ranges:
            return
        text = self._buffer_text()
        for c in self.comments:
            r = self.ranges.get(c.id)
            if r is None or r[1] > len(text):
                continue
            c.prefix, c.suffix = model.context(r, text)

    def _check_disk(self):
        path = self.sidecar
        if not path:
            return
        stamp = _stamp(path)
        if stamp == self._last_stamp:
            return
        self._last_stamp = stamp
        if stamp is None:
            if self.load_error:          # a broken file was deleted
                self.load_error = None
                self.emit("changed")
                if self._save_owed:
                    self._schedule_save()
            return
        data = _read(path)
        # (A broken file put back exactly as last synced must still clear the error.)
        if data is None or (data == self._last_synced and not self.load_error):
            return
        self._apply(data)

    def _apply(self, data: bytes):
        try:
            incoming = model.decode(data)
        except model.CommentsFileError as error:
            self.load_error = _("Couldn't read {name}: {error}").format(
                name=os.path.basename(self.sidecar or "the comments file"), error=error)
            self.emit("changed")
            return
        self.load_error = None
        merged = model.merge(self._base, self.comments, incoming, self._deleted)
        self._base = model.clone(incoming)
        self._last_synced = data
        self._written.update((c.id, (c.quote, c.prefix, c.suffix)) for c in incoming)
        self.comments = merged
        self._reanchor()
        if (self._save_owed or model.has_missing_ids(data)
                or [c.to_json() for c in merged] != [c.to_json() for c in incoming]):
            self._schedule_save()   # write back our unsaved changes / stable ids

    def _start_polling(self):
        if self._poll_id is None and self._path:
            self._poll_id = GLib.timeout_add_seconds(1, self._poll)

    def _poll(self):
        self._check_disk()
        return True

    def _stop_polling(self):
        if self._poll_id is not None:
            GLib.source_remove(self._poll_id)
            self._poll_id = None


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _read(path) -> Optional[bytes]:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _rgba(spec) -> Gdk.RGBA:
    color = Gdk.RGBA()
    color.parse(spec)
    return color


class _no_hemingway:
    """Lets Accept replace text while Hemingway mode is on."""

    def __init__(self, buffer):
        self.buffer = buffer
        self.saved = None

    def __enter__(self):
        if hasattr(self.buffer.props, "hemingway_mode"):
            self.saved = self.buffer.props.hemingway_mode
            self.buffer.props.hemingway_mode = False

    def __exit__(self, *exc):
        if self.saved is not None:
            self.buffer.props.hemingway_mode = self.saved
        return False


# ======================================================================
# Sidebar


def inline_markdown(text: str) -> str:
    """Comment text with inline Markdown (bold, italic, code, links) as
    Pango markup."""
    stash = []

    def keep(markup):
        stash.append(markup)
        return f"\ue000{len(stash) - 1}\ue001"   # private-use marks (GLib stops at NUL)

    s = re.sub(r"`([^`\n]+)`", lambda m: keep(f"<tt>{GLib.markup_escape_text(m.group(1))}</tt>"), text)
    s = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)",
               lambda m: keep(f"<a href=\"{GLib.markup_escape_text(m.group(2))}\">"
                              f"{GLib.markup_escape_text(m.group(1))}</a>"), s)
    s = GLib.markup_escape_text(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<i>\1</i>", s)
    return re.sub("\ue000(\\d+)\ue001", lambda m: stash[int(m.group(1))], s)


def relative_time(value: Optional[str]) -> str:
    d = model.parse_date(value)
    if d is None:
        return ""
    seconds = (datetime.now(timezone.utc) - d).total_seconds()
    if seconds < 60:
        return _("now")
    if seconds < 3600:
        return _("{n} min. ago").format(n=int(seconds // 60))
    if seconds < 86400:
        return _("{n} hr. ago").format(n=int(seconds // 3600))
    if seconds < 7 * 86400:
        return _("{n} days ago").format(n=int(seconds // 86400)) if seconds >= 2 * 86400 else _("yesterday")
    return d.astimezone().strftime("%x")


def _valid_markup(markup: str) -> bool:
    try:
        Pango.parse_markup(markup, -1, "\0")
        return True
    except GLib.Error:
        return False


def _label(text="", css=(), wrap=True, xalign=0.0, selectable=False, markup=False, lines=0):
    label = Gtk.Label(xalign=xalign, wrap=wrap, selectable=selectable)
    # Keep the natural width small so the sidebar stays narrow; the label
    # still fills (and wraps at) the width it's given.
    label.set_max_width_chars(24)
    if wrap:
        label.set_wrap_mode(2)   # Pango.WrapMode.WORD_CHAR
    if markup and _valid_markup(text):
        label.set_markup(text)
    elif markup:   # e.g. crossed emphasis like **a _b** c_: show it as typed
        label.set_text(re.sub(r"<[^>]*>", "", text).replace("&lt;", "<").replace("&gt;", ">")
                       .replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&"))
    else:
        label.set_text(text)
    if lines:
        label.set_lines(lines)
        label.set_ellipsize(3)   # Pango.EllipsizeMode.END
    for c in css:
        label.add_css_class(c)
    return label


def _avatar(name: str, size: int) -> Gtk.Widget:
    """Initials in a colored circle; Claude gets its own mark."""
    if model.author_is_claude(name):
        mark = Gtk.Image(icon_name="pilcrow-sparkle-symbolic", pixel_size=size // 2,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        mark.set_size_request(size, size)
        mark.add_css_class("claude-avatar")
        return mark
    return Adw.Avatar(size=size, text=name or "?", show_initials=True)


def _icon_button(icon, tooltip, callback, sensitive=True):
    button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, sensitive=sensitive)
    button.add_css_class("flat")
    button.add_css_class("circular")
    button.connect("clicked", lambda *_: callback())
    return button


def _text_area(min_lines=2) -> Gtk.TextView:
    view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                        top_margin=6, bottom_margin=6, left_margin=8, right_margin=8)
    view.add_css_class("comment-entry")
    view.set_size_request(-1, 18 * min_lines + 12)
    return view


def _view_text(view: Gtk.TextView) -> str:
    buf = view.get_buffer()
    return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)


def _with_placeholder(view: Gtk.TextView, placeholder: str) -> Gtk.Widget:
    """A frame around `view` with a placeholder (GtkTextView has none)."""
    overlay = Gtk.Overlay()
    frame = Gtk.Frame(child=view)
    frame.add_css_class("comment-entry-frame")
    overlay.set_child(frame)
    hint = Gtk.Label(label=placeholder, xalign=0, yalign=0, can_target=False,
                     margin_start=9, margin_top=7, wrap=True, max_width_chars=24)
    hint.add_css_class("dim-label")
    overlay.add_overlay(hint)

    def sync(*_):
        hint.set_visible(view.get_buffer().get_char_count() == 0)
    view.get_buffer().connect("changed", sync)
    overlay.hint = hint
    return overlay


class CommentsSidebar(Gtk.Box):
    __gtype_name__ = "ApostropheCommentsSidebar"

    def __init__(self, controller: CommentsController):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.controller = controller
        self.settings = Settings.new()
        self.add_css_class("comments-sidebar")
        self.set_hexpand(False)   # don't inherit hexpand from children
        self._rebuild_id = None
        self._timer_id = None
        self._reply_drafts: Dict[str, str] = {}
        self._working_labels: Dict[str, tuple] = {}
        self._notice_id = None

        self.append(self._build_header())
        self.append(Gtk.Separator())
        self.append(self._build_composer())
        self.append(Gtk.Separator())
        self.scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                            margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        self.scroller.set_child(self.list)
        self.append(self.scroller)
        self.append(Gtk.Separator())
        self.append(self._build_footer())

        controller.connect("changed", lambda *_: self._schedule_rebuild())
        controller.connect("active-changed", lambda *_: self._schedule_rebuild(scroll=True))
        controller.connect("selection-changed", lambda *_: self._update_composer())
        controller.connect("composer-requested", lambda *_: GLib.timeout_add(80, self._focus_composer))
        controller.connect("notify::is-open", lambda *_: self._schedule_rebuild())
        self._update_composer()
        self._rebuild()

    WIDTH = 340

    def clamped(self) -> Gtk.Widget:
        """The sidebar at a fixed width, so it doesn't shift as its content
        changes (GtkBox measures through its layout manager, so the width is
        set from outside)."""
        self.set_size_request(self.WIDTH, -1)
        return Adw.Clamp(child=self, maximum_size=self.WIDTH, tightening_threshold=self.WIDTH)

    # -- header ----------------------------------------------------------

    def _build_header(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        top = Gtk.Box(spacing=6)
        title = _label(_("Comments"), css=("heading",), wrap=False)
        title.set_hexpand(True)
        top.append(title)
        top.append(_icon_button("window-close-symbolic", _("Close comments (Ctrl+Alt+C)"),
                                lambda: self.controller.set_property("is-open", False)))
        box.append(top)

        box.append(_label(_("Commenting as"), css=("caption", "dim-label"), wrap=False))
        row = Gtk.Box(spacing=8)
        self.author_avatar = _avatar(self.settings.get_string("comment-author") or "?", 24)
        self.author_avatar_holder = Adw.Bin(child=self.author_avatar)
        row.append(self.author_avatar_holder)
        entry = Gtk.Entry(placeholder_text=_("Your name"), hexpand=True)
        self.settings.bind("comment-author", entry, "text", Gio.SettingsBindFlags.DEFAULT)
        entry.connect("changed", self._on_author_changed)
        row.append(entry)
        box.append(row)

        switch = Gtk.Box(homogeneous=True)
        switch.add_css_class("linked")
        self.open_toggle = Gtk.ToggleButton(active=True)
        self.resolved_toggle = Gtk.ToggleButton(group=self.open_toggle)
        self.open_toggle.connect("toggled", self._on_filter_toggled)
        switch.append(self.open_toggle)
        switch.append(self.resolved_toggle)
        box.append(switch)
        return box

    def _on_author_changed(self, entry):
        self.author_avatar_holder.set_child(_avatar(entry.get_text() or "?", 24))

    def _on_filter_toggled(self, *_):
        self.controller.props.showing_resolved = not self.open_toggle.get_active()

    # -- composer --------------------------------------------------------

    def _build_composer(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)

        self.whole_doc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head = Gtk.Box(spacing=6)
        head.append(Gtk.Image(icon_name="text-x-generic-symbolic"))
        head.append(_label(_("On the whole document"), css=("heading",), wrap=False))
        self.whole_doc_box.append(head)
        self.whole_doc_box.append(_label(_("To comment on a passage, select it in the document."),
                                         css=("caption", "dim-label")))
        box.append(self.whole_doc_box)

        self.selection_quote = _label("", css=("comment-quote",), lines=3)
        box.append(self.selection_quote)

        self.draft = _text_area()
        self.draft_holder = _with_placeholder(self.draft, "")
        self._add_submit_keys(self.draft, self._submit)
        self.draft.get_buffer().connect("changed", lambda *_: self._update_composer_buttons())
        box.append(self.draft_holder)

        self.suggestion_view = _text_area(min_lines=1)
        self.suggestion_holder = _with_placeholder(self.suggestion_view, _("Replacement text"))
        self.suggestion_view.get_buffer().connect("changed", lambda *_: self._update_composer_buttons())
        self.suggestion_revealer = Gtk.Revealer(child=self.suggestion_holder)
        box.append(self.suggestion_revealer)

        buttons = Gtk.Box(spacing=6)
        self.suggest_toggle = Gtk.ToggleButton(tooltip_text=_("Propose replacement text that can be accepted in one click"))
        self.suggest_toggle.set_child(Adw.ButtonContent(icon_name="document-edit-symbolic",
                                                        label=_("Suggest Edit")))
        self.suggest_toggle.add_css_class("flat")
        self.suggest_toggle.connect("toggled", self._on_suggest_toggled)
        buttons.append(self.suggest_toggle)
        spacer = Gtk.Box(hexpand=True)
        buttons.append(spacer)
        self.ask_button = Gtk.Button(tooltip_text=_("Add the comment and have Claude answer it — "
                                                    "it can search the web (Ctrl+Shift+Enter)"))
        self.ask_button.set_child(Adw.ButtonContent(icon_name="pilcrow-sparkle-symbolic", label=_("Ask Claude")))
        self.ask_button.connect("clicked", lambda *_: self._submit(ask_claude=True))
        buttons.append(self.ask_button)
        self.comment_button = Gtk.Button(label=_("Comment"), tooltip_text=_("Add comment (Ctrl+Enter)"))
        self.comment_button.add_css_class("suggested-action")
        self.comment_button.connect("clicked", lambda *_: self._submit())
        buttons.append(self.comment_button)
        box.append(buttons)
        return box

    @staticmethod
    def _add_submit_keys(view, submit):
        keys = Gtk.EventControllerKey()

        def on_key(_controller, keyval, _code, state):
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
                submit(ask_claude=bool(state & Gdk.ModifierType.SHIFT_MASK))
                return True
            return False
        keys.connect("key-pressed", on_key)
        view.add_controller(keys)

    @property
    def _on_whole_document(self):
        return not self.controller.selected_text

    def _update_composer(self):
        whole = self._on_whole_document
        self.whole_doc_box.set_visible(whole)
        self.selection_quote.set_visible(not whole)
        self.selection_quote.set_text(self.controller.selected_text.strip())
        self.draft_holder.hint.set_text(_("Comment on the whole document…") if whole
                                        else _("Comment, or ask for an edit…"))
        self.suggest_toggle.set_visible(not whole)
        # A new selection starts a fresh suggestion.
        self.suggest_toggle.set_active(False)
        self.suggestion_view.get_buffer().set_text("")
        self._update_composer_buttons()

    def _on_suggest_toggled(self, toggle):
        on = toggle.get_active() and not self._on_whole_document
        if on and not _view_text(self.suggestion_view):
            self.suggestion_view.get_buffer().set_text(self.controller.selected_text)
        self.suggestion_revealer.set_reveal_child(on)
        self._update_composer_buttons()

    def _suggestion(self) -> Optional[str]:
        if self._on_whole_document or not self.suggest_toggle.get_active():
            return None
        text = _view_text(self.suggestion_view)
        return text if text != self.controller.selected_text else None

    def _update_composer_buttons(self):
        has_draft = bool(_view_text(self.draft).strip())
        self.comment_button.set_sensitive(has_draft or self._suggestion() is not None)
        self.ask_button.set_sensitive(has_draft)

    def _submit(self, ask_claude=False):
        body = _view_text(self.draft)
        if ask_claude and not body.strip():
            return
        if not body.strip() and self._suggestion() is None:
            return
        cid = self.controller.add_comment(body, self._suggestion())
        if cid:
            self.draft.get_buffer().set_text("")
            self.suggest_toggle.set_active(False)
            self.suggestion_view.get_buffer().set_text("")
            if ask_claude:
                self.controller.ask_claude(cid)

    def _focus_composer(self):
        self.draft.grab_focus()
        return False

    # -- footer ----------------------------------------------------------

    def _build_footer(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      margin_start=12, margin_end=12, margin_top=10, margin_bottom=12)
        popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.review_button = Gtk.MenuButton(halign=Gtk.Align.START)
        self.review_button.set_child(Adw.ButtonContent(icon_name="pilcrow-sparkle-symbolic",
                                                       label=_("Review with Claude")))
        self.review_button.add_css_class("flat")
        popover = Gtk.Popover(child=popover_box)
        popover.add_css_class("menu")
        for label, kind in ((_("Copy Prompt: Review This Document"), "review"),
                            (_("Copy Prompt: Respond to My Comments"), "respond")):
            item = Gtk.Button(label=label)
            item.add_css_class("flat")
            item.get_child().set_xalign(0)
            item.connect("clicked", lambda _b, k=kind: (popover.popdown(), self._copy_prompt(k)))
            popover_box.append(item)
            if kind == "respond":
                self.respond_item = item
        self.review_button.set_popover(popover)
        box.append(self.review_button)
        self.footer_note = _label("", css=("caption", "dim-label"))
        box.append(self.footer_note)
        return box

    def _update_footer(self):
        has_file = self.controller.path is not None
        self.review_button.set_sensitive(has_file)
        self.respond_item.set_sensitive(self.controller.open_count > 0)
        self.review_button.set_tooltip_text(
            _("Copy a prompt that asks Claude to comment here") if has_file
            else _("Save the document first so Claude can open it"))
        if self._notice_id is None and self.controller.unsaveable:
            self.footer_note.set_text(
                _("This document isn't stored on this computer, so comments on it can't be "
                  "saved. They last until you close it."))
        elif self._notice_id is None:
            self.footer_note.set_text(
                _("Paste the prompt into Claude with file access. Its comments appear here. "
                  "To ask about one comment, use ✦ on it.") if has_file
                else _("Save the document to let Claude comment on it."))

    def _copy_prompt(self, kind):
        window = self.get_root()
        # Make sure Claude reads the latest text.
        if window is not None and getattr(window, "did_change", False):
            window.activate_action("win.save", None)
        prompt = self.controller.review_prompt(kind)
        if not prompt:
            return
        self.get_clipboard().set(prompt)
        self.footer_note.set_text(_("Prompt copied — paste it into Claude. New comments show up "
                                    "here as Claude writes them."))
        if self._notice_id:
            GLib.source_remove(self._notice_id)

        def clear():
            self._notice_id = None
            self._update_footer()
            return False
        self._notice_id = GLib.timeout_add_seconds(6, clear)

    # -- threads ---------------------------------------------------------

    def _schedule_rebuild(self, scroll=False):
        self._scroll_pending = getattr(self, "_scroll_pending", False) or scroll
        if self._rebuild_id is None:
            self._rebuild_id = GLib.timeout_add(60, self._rebuild)

    def _visible_comments(self) -> List[DocComment]:
        c = self.controller
        by_id = {x.id: x for x in c.comments}
        ordered = [by_id[i] for i in c.order if i in by_id]
        ordered += [x for x in c.comments if x.id not in set(c.order)]
        # Whole-document comments first, then by position, then lost anchors.
        ordered = [x for x in ordered if not x.quote] + [x for x in ordered if x.quote]
        return [x for x in ordered if x.resolved == c.showing_resolved]

    def _rebuild(self):
        self._rebuild_id = None
        c = self.controller
        open_count = c.open_count
        self.open_toggle.set_label(_("Open ({n})").format(n=open_count))
        self.resolved_toggle.set_label(_("Resolved ({n})").format(n=len(c.comments) - open_count))
        if self.open_toggle.get_active() == c.showing_resolved:
            self.open_toggle.set_active(not c.showing_resolved)
            self.resolved_toggle.set_active(c.showing_resolved)
        self._update_footer()
        if not c.props.is_open:
            self._signature = None
            return False

        # Skip rebuilding when nothing shown has changed (e.g. typing in the
        # editor outside any comment).
        signature = repr((c.showing_resolved, c.active_id, c.load_error,
                          sorted(c.claude_started), sorted(c.claude_errors.items()),
                          [(x.to_json(), c.is_anchored(x.id)) for x in self._visible_comments()]))
        if signature == getattr(self, "_signature", None) and not getattr(self, "_scroll_pending", False):
            return False
        self._signature = signature

        # Keep a reply being typed (and its focus) across the rebuild.
        focused_reply = None
        root = self.get_root()
        focus = root.get_focus() if root else None
        for cid, (entry, _unused) in getattr(self, "_reply_entries", {}).items():
            self._reply_drafts[cid] = entry.get_text()
            if focus is not None and (focus is entry or focus.is_ancestor(entry)):
                focused_reply = cid
        self._reply_entries = {}
        self._working_labels = {}

        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)

        if c.load_error:
            warn = _label(c.load_error + "\n" + _("Fix or delete the file — Pilcrow reloads it automatically."),
                          css=("warning", "caption"), selectable=True)
            self.list.append(warn)

        items = self._visible_comments()
        if not items:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=32)
            empty.append(Gtk.Image(icon_name="pilcrow-comment-symbolic", pixel_size=32,
                                   css_classes=["dim-label"]))
            empty.append(_label(_("No resolved comments") if c.showing_resolved else _("No open comments"),
                                css=("dim-label",), xalign=0.5))
            self.list.append(empty)

        active_card = None
        for comment in items:
            card = self._card(comment)
            self.list.append(card)
            if comment.id == c.active_id:
                active_card = card

        if focused_reply and focused_reply in self._reply_entries:
            entry = self._reply_entries[focused_reply][0]
            entry.grab_focus()
            entry.set_position(-1)

        self._update_timer()
        if active_card is not None and getattr(self, "_scroll_pending", False):
            GLib.idle_add(self._scroll_to, active_card)
        self._scroll_pending = False
        return False

    def _scroll_to(self, card):
        ok, rect = card.compute_bounds(self.list)
        if ok:
            adj = self.scroller.get_vadjustment()
            target = rect.get_y() + rect.get_height() / 2 - adj.get_page_size() / 2
            adj.set_value(max(adj.get_lower(), min(target, adj.get_upper() - adj.get_page_size())))
        return False

    def _card(self, comment: DocComment) -> Gtk.Widget:
        c = self.controller
        cid = comment.id
        active = cid == c.active_id
        anchored = c.is_anchored(cid)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("comment-card")
        if active:
            card.add_css_class("active")

        # header
        header = Gtk.Box(spacing=8)
        header.append(_avatar(comment.author, 24))
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        names.append(_label(comment.author or _("Unknown"), css=("heading",), wrap=False, lines=1))
        when = relative_time(comment.created_at)
        if when:
            names.append(_label(when, css=("caption", "dim-label"), wrap=False))
        header.append(names)
        if not comment.resolved:
            header.append(_icon_button("pilcrow-sparkle-symbolic",
                                       _("Ask Claude to answer this thread — it can search the web"),
                                       lambda: c.ask_claude(cid), sensitive=not c.is_claude_working(cid)))
            header.append(_icon_button("object-select-symbolic",
                                       _("Resolve — mark as done without changing the text"),
                                       lambda: c.set_resolved(cid, True)))
        else:
            header.append(_icon_button("edit-undo-symbolic", _("Reopen"),
                                       lambda: c.set_resolved(cid, False)))
        header.append(self._card_menu(comment))
        card.append(header)

        # anchor
        if not comment.quote:
            anchor = Gtk.Box(spacing=6)
            anchor.append(Gtk.Image(icon_name="text-x-generic-symbolic", css_classes=["dim-label"]))
            anchor.append(_label(_("On the whole document"), css=("caption", "dim-label"), wrap=False))
            card.append(anchor)
        else:
            card.append(_label(comment.quote.strip(), css=("comment-quote",), lines=3))
            if not anchored:
                card.append(_label("⚠ " + _("This text is no longer in the document."),
                                   css=("caption", "warning")))

        if comment.body:
            card.append(_label(inline_markdown(comment.body), selectable=True, markup=True))
        if comment.suggestion is not None:
            card.append(self._suggestion_box(comment.quote, comment.suggestion,
                                             not comment.resolved, anchored,
                                             lambda: c.accept(cid)))

        for reply in comment.replies:
            card.append(self._reply_row(comment, reply, anchored))

        if c.is_claude_working(cid):
            row = Gtk.Box(spacing=8)
            row.add_css_class("caption")
            row.append(Adw.Spinner())
            label = _label("", css=("dim-label",), wrap=False)
            label.set_hexpand(True)
            row.append(label)
            cancel = Gtk.Button(label=_("Cancel"))
            cancel.add_css_class("flat")
            cancel.connect("clicked", lambda *_: c.cancel_claude(cid))
            row.append(cancel)
            card.append(row)
            self._working_labels[cid] = (label, c.claude_started[cid])
        elif cid in c.claude_errors:
            err = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            err.append(_label("⚠ " + c.claude_errors[cid], css=("caption", "warning"), selectable=True))
            buttons = Gtk.Box(spacing=6)
            for text, cb in ((_("Try Again"), lambda *_: c.ask_claude(cid)),
                             (_("Dismiss"), lambda *_: c.dismiss_claude_error(cid))):
                b = Gtk.Button(label=text)
                b.add_css_class("flat")
                b.connect("clicked", cb)
                buttons.append(b)
            err.append(buttons)
            card.append(err)

        if active and not comment.resolved:
            row = Gtk.Box(spacing=4)
            entry = Gtk.Entry(placeholder_text=_("Reply…"), hexpand=True)
            entry.set_text(self._reply_drafts.get(cid, ""))
            send = _icon_button("mail-send-symbolic", _("Reply"), lambda: self._send_reply(cid))
            ask = _icon_button("pilcrow-sparkle-symbolic", _("Reply and ask Claude to answer"),
                               lambda: self._send_reply(cid, ask_claude=True))

            def sync(*_):
                has = bool(entry.get_text().strip())
                send.set_sensitive(has)
                ask.set_sensitive(has and not c.is_claude_working(cid))
                self._reply_drafts[cid] = entry.get_text()
            entry.connect("changed", sync)
            entry.connect("activate", lambda *_: self._send_reply(cid))
            sync()
            row.append(entry)
            row.append(send)
            row.append(ask)
            card.append(row)
            self._reply_entries[cid] = (entry, None)

        click = Gtk.GestureClick()
        click.connect("released", lambda *_: c.reveal(cid) if c.active_id != cid else None)
        card.add_controller(click)
        return card

    def _card_menu(self, comment):
        button = Gtk.MenuButton(icon_name="view-more-symbolic", tooltip_text=_("More"))
        button.add_css_class("flat")
        button.add_css_class("circular")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        popover = Gtk.Popover(child=box)
        popover.add_css_class("menu")
        copy = Gtk.Button(label=_("Copy Comment"))
        copy.add_css_class("flat")
        copy.get_child().set_xalign(0)
        copy.connect("clicked", lambda *_: (popover.popdown(), self.get_clipboard().set(comment.body)))
        delete = Gtk.Button(label=_("Delete Thread"))
        delete.add_css_class("flat")
        delete.add_css_class("error")
        delete.get_child().set_xalign(0)
        delete.connect("clicked", lambda *_: (popover.popdown(), self.controller.delete(comment.id)))
        box.append(copy)
        box.append(delete)
        button.set_popover(popover)
        return button

    def _reply_row(self, comment, reply, anchored):
        c = self.controller
        row = Gtk.Box(spacing=8)
        row.add_css_class("comment-reply")
        row.append(_avatar(reply.author, 20))
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        head = Gtk.Box(spacing=6)
        head.append(_label(reply.author or _("Unknown"), css=("heading",), wrap=False, lines=1))
        when = relative_time(reply.created_at)
        if when:
            head.append(_label(when, css=("caption", "dim-label"), wrap=False))
        col.append(head)
        if reply.body:
            col.append(_label(inline_markdown(reply.body), selectable=True, markup=True))
        if reply.suggestion is not None:
            col.append(self._suggestion_box(comment.quote, reply.suggestion, not comment.resolved,
                                            anchored, lambda: c.accept(comment.id, reply.id)))
        row.append(col)

        # Right-click: Delete Reply
        menu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        popover = Gtk.Popover(child=menu_box, has_arrow=False)
        popover.add_css_class("menu")
        popover.set_parent(row)
        delete = Gtk.Button(label=_("Delete Reply"))
        delete.add_css_class("flat")
        delete.add_css_class("error")
        delete.connect("clicked", lambda *_: (popover.popdown(), c.delete_reply(comment.id, reply.id)))
        menu_box.append(delete)
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)

        def on_press(_gesture, _n, x, y):
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
            popover.set_pointing_to(rect)
            popover.popup()
        click.connect("pressed", on_press)
        row.add_controller(click)
        row.connect("unrealize", lambda *_: popover.unparent() if popover.get_parent() else None)
        return row

    def _suggestion_box(self, old, new, show_accept, can_accept, accept):
        applied = old == new   # the document already reads this way
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("comment-suggestion")
        box.append(_label(_("Accepted") if applied else _("Suggested edit"),
                          css=("caption-heading", "dim-label"), wrap=False))
        if old and not applied:
            box.append(_label(f"<s>{GLib.markup_escape_text(old)}</s>", css=("suggestion-old",),
                              markup=True, lines=4))
        if new:
            box.append(_label(new, css=("suggestion-new",), selectable=True))
        else:
            box.append(_label(f"<i>{_('(delete)')}</i>", css=("suggestion-new",), markup=True))
        if show_accept and not applied:
            button = Gtk.Button(halign=Gtk.Align.START, sensitive=can_accept)
            button.set_child(Adw.ButtonContent(icon_name="object-select-symbolic", label=_("Accept")))
            button.add_css_class("suggestion-accept")
            button.add_css_class("pill")
            button.set_tooltip_text(_("Replace the quoted text with this suggestion (Ctrl+Z to undo)")
                                    if can_accept else _("The quoted text is no longer in the document"))
            button.connect("clicked", lambda *_: accept())
            box.append(button)
        return box

    def _send_reply(self, cid, ask_claude=False):
        entry = self._reply_entries.get(cid, (None,))[0]
        if entry is None:
            return
        body = entry.get_text().strip()
        if not body:
            return
        self._reply_drafts.pop(cid, None)
        entry.set_text("")
        self.controller.reply(cid, body)
        if ask_claude:
            self.controller.ask_claude(cid)

    # -- "Claude is researching… 0:42" ----------------------------------

    def _update_timer(self):
        self._show_elapsed()
        if self._working_labels and self._timer_id is None:
            self._timer_id = GLib.timeout_add_seconds(1, self._tick)

    def _tick(self):
        if not self._working_labels:
            self._timer_id = None
            return False
        self._show_elapsed()
        return True

    def _show_elapsed(self):
        now = time.monotonic()
        for label, started in self._working_labels.values():
            seconds = max(0, int(now - started))
            label.set_text(_("Claude is researching… {m}:{s:02d}").format(m=seconds // 60, s=seconds % 60))
