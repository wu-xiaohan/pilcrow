# SPDX-License-Identifier: GPL-3.0-only
# fork change: review comments (ported from Pilcrow for macOS).
"""Review comments: the data model, the JSON sidecar format, anchoring and
the live merge. Pure Python (no GTK), so it can be unit tested.

Comments live in a JSON sidecar next to the document
(``essay.md`` → ``essay.md.comments.json``) so the Markdown itself stays
clean and any tool, Claude included, can add comments by editing that one
file. A comment anchors to the exact text it quotes rather than to offsets,
so it survives edits elsewhere. Decoding is deliberately lenient: hand- or
LLM-written entries may omit ids, dates, replies or flags.

All offsets are Python ``str`` indices, which match GtkTextIter character
offsets (both count Unicode code points).
"""

import json
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

SIDECAR_SUFFIX = ".comments.json"

Range = Tuple[int, int]   # (start, end), end exclusive


def sidecar_path(document_path: str) -> str:
    """``…/essay.md`` → ``…/essay.md.comments.json``"""
    return document_path + SIDECAR_SUFFIX


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_date(value) -> Optional[datetime]:
    """ISO 8601, read leniently (with or without fractional seconds, or a
    bare day). Unreadable dates become None rather than failing the file."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def _str(value, default="") -> str:
    return value if isinstance(value, str) else default


def _opt_str(value) -> Optional[str]:
    return value if isinstance(value, str) else None


@dataclass
class CommentReply:
    author: str
    body: str
    suggestion: Optional[str] = None
    id: str = field(default_factory=lambda: str(uuid.uuid4()).upper())
    created_at: Optional[str] = field(default_factory=now_iso)

    @classmethod
    def from_json(cls, d) -> "CommentReply":
        d = d if isinstance(d, dict) else {}
        created = parse_date(d.get("createdAt"))
        return cls(id=_str(d.get("id")), author=_str(d.get("author")),
                   created_at=d.get("createdAt") if created else None,
                   body=_str(d.get("body")), suggestion=_opt_str(d.get("suggestion")))

    def to_json(self) -> dict:
        out = {"id": self.id, "author": self.author, "body": self.body}
        if self.created_at:
            out["createdAt"] = self.created_at
        if self.suggestion is not None:
            out["suggestion"] = self.suggestion
        return out


@dataclass
class DocComment:
    author: str
    quote: str                       # exact document text ("" = whole document)
    body: str
    suggestion: Optional[str] = None  # replacement for `quote` (None = plain comment)
    prefix: Optional[str] = None      # text just before / after the quote, to pick
    suffix: Optional[str] = None      # the right occurrence when it repeats
    resolved: bool = False
    replies: List[CommentReply] = field(default_factory=list)
    id: str = field(default_factory=lambda: str(uuid.uuid4()).upper())
    created_at: Optional[str] = field(default_factory=now_iso)

    @classmethod
    def from_json(cls, d) -> "DocComment":
        d = d if isinstance(d, dict) else {}
        created = parse_date(d.get("createdAt"))
        replies = d.get("replies")
        return cls(id=_str(d.get("id")), author=_str(d.get("author")),
                   created_at=d.get("createdAt") if created else None,
                   quote=_str(d.get("quote")), prefix=_opt_str(d.get("prefix")),
                   suffix=_opt_str(d.get("suffix")), body=_str(d.get("body")),
                   suggestion=_opt_str(d.get("suggestion")),
                   resolved=d.get("resolved") is True,
                   replies=[CommentReply.from_json(r) for r in replies]
                   if isinstance(replies, list) else [])

    def to_json(self) -> dict:
        out = {"id": self.id, "author": self.author, "quote": self.quote,
               "body": self.body, "resolved": self.resolved,
               "replies": [r.to_json() for r in self.replies]}
        if self.created_at:
            out["createdAt"] = self.created_at
        for key, value in (("prefix", self.prefix), ("suffix", self.suffix),
                           ("suggestion", self.suggestion)):
            if value is not None:
                out[key] = value
        return out

    @property
    def latest_suggestion(self) -> Optional[str]:
        """The most recent suggestion in the thread (a reply's, else its own)."""
        for r in reversed(self.replies):
            if r.suggestion is not None:
                return r.suggestion
        return self.suggestion


class CommentsFileError(ValueError):
    pass


def decode(data: bytes) -> List[DocComment]:
    """Parses a sidecar. Raises CommentsFileError when it isn't valid JSON
    or isn't shaped like a comments file."""
    try:
        root = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CommentsFileError(str(error)) from error
    if not isinstance(root, dict):
        raise CommentsFileError("expected a JSON object with a \"comments\" list")
    raw = root.get("comments", [])
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise CommentsFileError("\"comments\" should be a list")
    comments = [DocComment.from_json(c) for c in raw]
    normalize_ids(comments)
    return comments


def has_missing_ids(data: bytes) -> bool:
    """Whether a sidecar has comments or replies without an "id" (they get
    one from `normalize_ids`, which should then be written back, since the
    derived ids change when the content or order changes)."""
    try:
        root = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    raw = root.get("comments") if isinstance(root, dict) else None
    if not isinstance(raw, list):
        return False

    def missing(item):
        return isinstance(item, dict) and not (isinstance(item.get("id"), str) and item["id"].strip())
    for c in raw:
        if missing(c):
            return True
        replies = c.get("replies") if isinstance(c, dict) else None
        if isinstance(replies, list) and any(missing(r) for r in replies):
            return True
    return False


def encode(comments: List[DocComment], about: Optional[str] = None) -> bytes:
    root = {"version": 1, "comments": [c.to_json() for c in comments]}
    if about:
        root["about"] = about
    return (json.dumps(root, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def about_text(document_name: Optional[str]) -> str:
    name = document_name or "the document"
    return (f"Review comments for {name}, shown in Pilcrow's comments sidebar. "
            "Each comment is attached to its exact \"quote\" from the document; a \"suggestion\" "
            "(on a comment or a reply) is replacement text for that quote, applied with one click.")


def stable_hash(s: str) -> str:
    """FNV-1a, 64-bit: deterministic across runs (same as the macOS app)."""
    h = 0xcbf29ce484222325
    for b in s.encode("utf-8"):
        h = ((h ^ b) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return format(h, "x")


def normalize_ids(comments: List[DocComment]) -> None:
    """Gives every comment and reply a unique, non-empty id. Missing ids are
    derived from content (not random) so re-reading the same file yields the
    same ids, which keeps the live merge stable."""
    used: Set[str] = set()

    def unique(ident: str, seed: str) -> str:
        base = ident.strip() or "auto-" + stable_hash(seed)
        candidate, n = base, 2
        while candidate in used:
            candidate = f"{base}-{n}"
            n += 1
        used.add(candidate)
        return candidate

    for i, c in enumerate(comments):
        c.id = unique(c.id, f"{i}|{c.author}|{c.quote}|{c.body}")
        for j, r in enumerate(c.replies):
            r.id = unique(r.id, f"{c.id}|{j}|{r.author}|{r.body}")


# --------------------------------------------------------------------------
# Edits and anchoring


@dataclass(frozen=True)
class TextChange:
    location: int
    old_length: int
    new_length: int

    @property
    def delta(self) -> int:
        return self.new_length - self.old_length


def _common_prefix(a: str, b: str) -> int:
    lo, hi = 0, min(len(a), len(b))
    while lo < hi:   # binary search with C-level slice compares
        mid = (lo + hi + 1) // 2
        if a[:mid] == b[:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _common_suffix(a: str, b: str, limit: int) -> int:
    lo, hi = 0, limit
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[len(a) - mid:] == b[len(b) - mid:]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def text_change(old: str, new: str) -> Optional[TextChange]:
    """The single contiguous change that turns `old` into `new`. Exact for a
    single insert or delete, which is how GtkTextBuffer reports edits."""
    if old == new:
        return None
    p = _common_prefix(old, new)
    s = _common_suffix(old, new, min(len(old), len(new)) - p)
    return TextChange(p, len(old) - p - s, len(new) - p - s)


def map_range(r: Range, c: TextChange, keep_empty: bool = False) -> Optional[Range]:
    """Carries a comment's range through an edit. Returns None when the
    commented text was deleted (or swallowed by a larger edit).

    - Insertions exactly at the start or end of the range stay outside it.
    - Edits inside the range keep the comment on the new text.
    - GTK replaces a selection as a delete followed by an insert. With
      `keep_empty`, deleting exactly the commented text leaves an empty range
      instead of None, and an insert at an empty range fills it; so replacing
      the commented text (e.g. accepting a suggestion) keeps the comment.
    """
    s, t = r
    e_start, e_end = c.location, c.location + c.old_length
    if s == t and c.old_length == 0 and e_start == s:
        return (s, s + c.new_length)                       # fills an emptied range
    if e_end <= s:
        return (s + c.delta, t + c.delta)                  # entirely before
    if e_start >= t:
        return r                                           # entirely after
    if e_start >= s and e_end <= t:                        # inside / exact
        length = (t - s) + c.delta
        if length > 0 or (keep_empty and length == 0):
            return (s, s + length)
        return None
    # Partial overlap, or an edit wider than the comment: keep what survives.
    new_s = e_start + c.new_length if e_start < s else s
    new_t = e_start if e_end > t else t + c.delta
    return (new_s, new_t) if new_t > new_s else None


def _occurrences(quote: str, text: str) -> List[Range]:
    out, start = [], 0
    while True:
        i = text.find(quote, start)
        if i < 0:
            break
        out.append((i, i + len(quote)))
        start = i + 1
    return out


def _whitespace_insensitive(quote: str, text: str) -> List[Range]:
    tokens = quote.split()
    if not tokens:
        return []
    pattern = r"\s+".join(re.escape(t) for t in tokens)
    return [(m.start(), m.end()) for m in re.finditer(pattern, text)]


def _match_before(text: str, location: int, prefix: str) -> int:
    n = 0
    while n < len(prefix) and location - 1 - n >= 0 and text[location - 1 - n] == prefix[-1 - n]:
        n += 1
    return n


def _match_after(text: str, location: int, suffix: str) -> int:
    n = 0
    while n < len(suffix) and location + n < len(text) and text[location + n] == suffix[n]:
        n += 1
    return n


def resolve(quote: str, prefix: Optional[str], suffix: Optional[str], text: str,
            near: Optional[int] = None, fuzzy: bool = True,
            require_context: bool = False) -> Optional[Range]:
    """Finds `quote` in `text`: exact matches first, then (optionally) one that
    ignores whitespace differences. With several occurrences, the one whose
    surroundings best match prefix/suffix wins, then the one nearest `near`
    (else the earliest). With `require_context`, a short quote must also
    match some of its context, so retyping a deleted word elsewhere doesn't
    capture it."""
    if not quote or not text:
        return None
    candidates = _occurrences(quote, text)
    if not candidates and fuzzy:
        candidates = _whitespace_insensitive(quote, text)
    if not candidates:
        return None
    pre, suf = prefix or "", suffix or ""

    def key(r: Range):
        score = _match_before(text, r[0], pre) + _match_after(text, r[1], suf)
        distance = abs(r[0] - near) if near is not None else r[0]
        return (score, -distance)

    best = max(candidates, key=key)
    if require_context and len(quote) < 24:
        available = min(len(pre), 8) + min(len(suf), 8)
        if available == 0 or key(best)[0] < min(8, available):
            return None
    return best


def context(r: Range, text: str, length: int = 32) -> Tuple[str, str]:
    """Up to `length` characters of context either side of `r`."""
    return text[max(0, r[0] - length):r[0]], text[r[1]:r[1] + length]


# --------------------------------------------------------------------------
# Live merge


def tombstone(item) -> str:
    """What identifies a deleted comment or reply besides its id, so that a
    new entry reusing the id (e.g. Claude's "claude-1") isn't taken for it."""
    return "\x00".join((item.author or "", item.body or "", item.created_at or ""))


def _is_deleted(item, deleted) -> bool:
    if item.id not in deleted:
        return False
    if isinstance(deleted, dict):
        return deleted[item.id] == tombstone(item)
    return True


def _merge_list(base, local, disk, deleted, combine):
    base_by_id = {}
    for b in base:
        base_by_id.setdefault(b.id, b)
    local_by_id = {}
    for item in local:
        local_by_id.setdefault(item.id, item)
    result, seen = [], set()
    for d in disk:
        if _is_deleted(d, deleted) or d.id in seen:
            continue
        seen.add(d.id)
        lo = local_by_id.get(d.id)
        if lo is None:
            result.append(d)
            continue
        b = base_by_id.get(d.id)
        if lo == b:
            result.append(d)          # unchanged here → disk's version
        elif d == b or lo == d:
            result.append(lo)         # unchanged on disk → ours
        else:
            result.append(combine(b, lo, d))
    for item in local:
        if item.id not in seen:
            seen.add(item.id)
            result.append(item)
    return result


def merge(base: List[DocComment], local: List[DocComment], disk: List[DocComment],
          deleted) -> List[DocComment]:
    """Three-way merge when the sidecar changes on disk while the document is
    open. `base` is the list as last read from / written to disk.

    - Changed on one side only → that side.
    - Changed on both → field by field (local wins per field); replies are
      merged by id the same way.
    - Missing on disk → kept (comments are never deleted by omission).
      Deleted here (`deleted`: id → `tombstone()`, or a set of ids) → not
      resurrected; a different entry that reuses a deleted id is kept.
    """
    def combine(b, lo, d):
        def pick(name):
            if b is None:
                return getattr(d, name)
            lv = getattr(lo, name)
            return lv if lv != getattr(b, name) else getattr(d, name)
        m = replace(d)
        for name in ("author", "quote", "prefix", "suffix", "body", "suggestion", "resolved"):
            setattr(m, name, pick(name))
        m.replies = _merge_list(b.replies if b else [], lo.replies, d.replies,
                                deleted, lambda _b, l, _d: l)
        return m

    return _merge_list(base, local, disk, deleted, combine)


def clone(comments: List[DocComment]) -> List[DocComment]:
    """Deep copy (so the base snapshot isn't mutated with the live list)."""
    return [replace(c, replies=[replace(r) for r in c.replies]) for c in comments]


def author_is_claude(name: str) -> bool:
    return name.strip().lower().startswith("claude")


def initials(name: str) -> str:
    letters = [w[0] for w in name.split()[:2] if w]
    return "".join(letters).upper() or "?"


AVATAR_PALETTE = ["#5c80bf", "#739966", "#9e70b3", "#4d949e", "#b88547", "#b3667a"]
CLAUDE_COLOR = "#d97857"


def author_color(name: str) -> str:
    if author_is_claude(name):
        return CLAUDE_COLOR
    h = int(stable_hash(name.strip().lower()), 16)
    return AVATAR_PALETTE[h % len(AVATAR_PALETTE)]


def ids_by_position(comments: List[DocComment], ranges: Dict[str, Range]) -> List[str]:
    anchored = sorted((c.id for c in comments if c.id in ranges), key=lambda i: ranges[i][0])
    return anchored + [c.id for c in comments if c.id not in ranges]


# ----------------------------------------------------------------------
# Finding a passage selected in the rendered preview in the Markdown source

def _letters(text: str) -> Tuple[str, List[int]]:
    """Only the letters and digits of `text`, lowercased, with each one's
    offset in `text`: what the rendered preview and the source have in common
    once markup, punctuation and whitespace are set aside."""
    chars, offsets = [], []
    for i, ch in enumerate(text):
        if ch.isalnum():
            chars.append(ch.lower()[0])
            offsets.append(i)
    return "".join(chars), offsets


def _find_all(needle: str, hay: str, start: int = 0, end: Optional[int] = None) -> List[int]:
    found, i = [], hay.find(needle, start, end)
    while i != -1:
        found.append(i)
        i = hay.find(needle, i + 1, end)
    return found


def source_range(selected: str, before: str, fraction: float, source: str) -> Optional[Range]:
    """The range of `source` (Markdown) that renders as `selected`.

    `before` is the rendered text just ahead of the selection and `fraction`
    how far into the rendered document it starts (0–1); both pick between
    repeated passages. Markup inside the passage (emphasis, link targets,
    list numbers) is allowed: when the whole passage doesn't match letter for
    letter, its start and end are found separately."""
    hay, offsets = _letters(source)
    needle, _ = _letters(selected)
    if not needle or not hay:
        return None
    context_, _ = _letters(before)
    context_ = context_[-80:]

    def best(starts: List[int]) -> int:
        def score(i):
            ahead = hay[max(0, i - len(context_)):i]
            ctx = _common_suffix(ahead, context_, len(ahead)) if context_ else 0
            return (-ctx, abs(i / len(hay) - fraction))
        return min(starts, key=score)

    starts = _find_all(needle, hay)
    if starts:
        i = best(starts)
        return offsets[i], offsets[i + len(needle) - 1] + 1

    # The passage spans markup the preview doesn't show: anchor its two ends.
    k = min(len(needle), 24)
    while k >= 4:
        head, tail = needle[:k], needle[-k:]
        heads = _find_all(head, hay)
        if heads:
            i = best(heads)
            reach = i + 3 * len(needle) + 400
            tails = _find_all(tail, hay, i, reach)
            if tails:
                j = tails[0] + k - 1
                return offsets[i], offsets[j] + 1
        k //= 2
    return None
