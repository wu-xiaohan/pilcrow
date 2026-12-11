# SPDX-License-Identifier: GPL-3.0-only
# fork change: tests for review comments (anchoring, merge, sidecar format,
# Claude prompt/output handling). Pure Python: no GTK needed.
#
#   python3 -m unittest tests.test_comments

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from apostrophe import comments_model as m  # noqa: E402
from apostrophe import comments_claude as cc  # noqa: E402
from apostrophe.comments_model import CommentReply, DocComment, TextChange  # noqa: E402


class DiffTests(unittest.TestCase):
    def test_insertion(self):
        self.assertEqual(m.text_change("hello world", "hello big world"), TextChange(6, 0, 4))

    def test_deletion_and_replacement(self):
        self.assertEqual(m.text_change("abcdef", "abef"), TextChange(2, 2, 0))
        self.assertEqual(m.text_change("the cat sat", "the dog sat"), TextChange(4, 3, 3))

    def test_identical_is_none(self):
        self.assertIsNone(m.text_change("same", "same"))

    def test_repeated_characters(self):
        # Typing "a" into "aaa": prefix/suffix overlap must not go negative.
        c = m.text_change("aaa", "aaaa")
        self.assertEqual((c.old_length, c.new_length), (0, 1))

    def test_emoji_counts_as_one_character(self):
        self.assertEqual(m.text_change("a😀b", "a😁b"), TextChange(1, 1, 1))


class MapTests(unittest.TestCase):
    r = (10, 15)

    def test_typing_before_shifts(self):
        self.assertEqual(m.map_range(self.r, TextChange(2, 0, 3)), (13, 18))

    def test_typing_after_unchanged(self):
        self.assertEqual(m.map_range(self.r, TextChange(20, 0, 3)), self.r)

    def test_insert_at_boundaries_stays_outside(self):
        self.assertEqual(m.map_range(self.r, TextChange(10, 0, 2)), (12, 17))
        self.assertEqual(m.map_range(self.r, TextChange(15, 0, 2)), self.r)

    def test_typing_inside_extends(self):
        self.assertEqual(m.map_range(self.r, TextChange(12, 0, 4)), (10, 19))

    def test_deleting_orphans(self):
        self.assertIsNone(m.map_range(self.r, TextChange(10, 5, 0)))
        self.assertIsNone(m.map_range(self.r, TextChange(5, 20, 0)))

    def test_partial_overlap_keeps_survivor(self):
        self.assertEqual(m.map_range(self.r, TextChange(8, 4, 0)), (8, 11))
        self.assertEqual(m.map_range(self.r, TextChange(13, 5, 0)), (10, 13))

    def test_replace_as_delete_then_insert_keeps_comment(self):
        # GTK replaces a selection (or accepts a suggestion) in two steps.
        emptied = m.map_range(self.r, TextChange(10, 5, 0), keep_empty=True)
        self.assertEqual(emptied, (10, 10))
        self.assertEqual(m.map_range(emptied, TextChange(10, 0, 8), keep_empty=True), (10, 18))

    def test_wider_delete_is_not_kept(self):
        self.assertIsNone(m.map_range(self.r, TextChange(5, 20, 0), keep_empty=True))

    def test_empty_range_shifts_with_edits_before(self):
        self.assertEqual(m.map_range((10, 10), TextChange(2, 3, 0), keep_empty=True), (7, 7))


class PreviewSelectionTests(unittest.TestCase):
    SRC = ("# Title\n\nSome **bold text** here, see [the docs](https://example.com/x) for more.\n\n"
           "1. first item\n2. second item\n\nSome bold text here again. 中文测试**内容**。\n")

    def find(self, selected, before="", fraction=0.0):
        r = m.source_range(selected, before, fraction, self.SRC)
        return self.SRC[r[0]:r[1]] if r else None

    def test_plain(self):
        self.assertEqual(self.find("bold text"), "bold text")

    def test_markup_inside(self):
        self.assertEqual(self.find("Some bold text here", "Title"), "Some **bold text** here")
        self.assertEqual(self.find("see the docs for more"),
                         "see [the docs](https://example.com/x) for more")
        self.assertEqual(self.find("first item\nsecond item"), "first item\n2. second item")

    def test_repeat_chosen_by_context(self):
        self.assertEqual(self.find("Some bold text here", "second item", 0.8), "Some bold text here")

    def test_cjk(self):
        self.assertEqual(self.find("测试内容"), "测试**内容")

    def test_many_occurrences(self):
        # The right occurrence wins even past thousands of earlier matches.
        src = "is " * 5000 + "the target is here"
        r = m.source_range("is", "the target ", 0.99, src)
        self.assertEqual(r, (len(src) - len("is here"), len(src) - len(" here")))

    def test_missing(self):
        self.assertIsNone(self.find("nothing like this"))
        self.assertIsNone(self.find("  "))


class ResolveTests(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(m.resolve("cat", None, None, "the cat sat"), (4, 7))

    def test_whitespace_insensitive(self):
        text = "one two\nthree four"
        self.assertEqual(m.resolve("two three", None, None, text), (4, 13))
        self.assertIsNone(m.resolve("two three", None, None, text, fuzzy=False))

    def test_context_picks_occurrence_past_thousands(self):
        text = "a cat. " * 3000 + "another cat there."
        r = m.resolve("cat", "another ", " there", text)
        self.assertEqual(text[r[0] - 8:r[1] + 6], "another cat there")

    def test_context_picks_occurrence(self):
        text = "a cat here. another cat there."
        self.assertEqual(m.resolve("cat", "another ", " there", text), (20, 23))

    def test_hint_breaks_ties(self):
        text = "x cat x cat x"
        self.assertEqual(m.resolve("cat", None, None, text, near=9), (8, 11))
        self.assertEqual(m.resolve("cat", None, None, text), (2, 5))

    def test_require_context(self):
        text = "the dog sat"
        self.assertIsNone(m.resolve("dog", "zzzzzz", "yyyyyy", text, require_context=True))
        self.assertEqual(m.resolve("dog", "the ", " sat", text, require_context=True), (4, 7))

    def test_context(self):
        self.assertEqual(m.context((4, 7), "the cat sat", length=3), ("he ", " sa"))


class FileTests(unittest.TestCase):
    def test_lenient_decode(self):
        data = json.dumps({"comments": [
            {"quote": "Teh", "body": "Typo.", "suggestion": "The"},
            {"author": "Claude", "quote": "x", "body": "y", "createdAt": "nonsense",
             "replies": [{"body": "ok"}], "resolved": "yes"},
        ]}).encode()
        comments = m.decode(data)
        self.assertEqual(len(comments), 2)
        self.assertTrue(comments[0].id.startswith("auto-"))
        self.assertIsNone(comments[1].created_at)
        self.assertFalse(comments[1].resolved)
        self.assertTrue(comments[1].replies[0].id)
        # Stable across reads.
        self.assertEqual([c.id for c in m.decode(data)], [c.id for c in comments])

    def test_duplicate_ids_made_unique(self):
        data = b'{"comments":[{"id":"a","quote":"1"},{"id":"a","quote":"2"}]}'
        self.assertEqual([c.id for c in m.decode(data)], ["a", "a-2"])

    def test_bad_files(self):
        for data in (b"{", b"[]", b'{"comments": 3}'):
            with self.assertRaises(m.CommentsFileError):
                m.decode(data)

    def test_round_trip(self):
        c = DocComment(author="Sam", quote="q", body="b", suggestion="",
                       replies=[CommentReply(author="Claude", body="r", suggestion="s")])
        again = m.decode(m.encode([c], m.about_text("essay.md")))
        self.assertEqual(again, [c])
        self.assertEqual(again[0].latest_suggestion, "s")

    def test_sidecar_path(self):
        self.assertEqual(m.sidecar_path("/a/essay.md"), "/a/essay.md.comments.json")

    def test_stable_hash_matches_fnv1a(self):
        self.assertEqual(m.stable_hash(""), "cbf29ce484222325")
        self.assertEqual(m.stable_hash("a"), "af63dc4c8601ec8c")


class MergeTests(unittest.TestCase):
    def c(self, cid, body="b", **kw):
        return DocComment(id=cid, author="A", quote="q", body=body, created_at=None, **kw)

    def test_new_on_disk_added_and_local_kept(self):
        merged = m.merge([], [self.c("local")], [self.c("disk")], set())
        self.assertEqual([x.id for x in merged], ["disk", "local"])

    def test_one_side_changes_win(self):
        base = [self.c("1")]
        disk = [self.c("1", body="disk")]
        self.assertEqual(m.merge(base, [self.c("1")], disk, set())[0].body, "disk")
        local = [self.c("1", body="local")]
        self.assertEqual(m.merge(base, local, [self.c("1")], set())[0].body, "local")

    def test_both_changed_merges_fields(self):
        base = [self.c("1")]
        local = [self.c("1", resolved=True)]
        disk = [self.c("1", body="disk", replies=[CommentReply("Claude", "hi", id="r1", created_at=None)])]
        merged = m.merge(base, local, disk, set())[0]
        self.assertTrue(merged.resolved)
        self.assertEqual(merged.body, "disk")
        self.assertEqual([r.id for r in merged.replies], ["r1"])

    def test_missing_on_disk_is_kept_but_deleted_stays_deleted(self):
        self.assertEqual(len(m.merge([self.c("1")], [self.c("1")], [], set())), 1)
        self.assertEqual(m.merge([], [], [self.c("gone")], {"gone"}), [])

    def test_reused_id_of_deleted_comment_is_kept(self):
        old = self.c("claude-1", "old body")
        tombstones = {old.id: m.tombstone(old)}
        self.assertEqual(m.merge([], [], [old], tombstones), [])   # resurrected copy: dropped
        new = self.c("claude-1", "new body")
        self.assertEqual([x.body for x in m.merge([], [], [new], tombstones)], ["new body"])

    def test_missing_ids_are_detected(self):
        self.assertTrue(m.has_missing_ids(b'{"comments": [{"quote": "a", "body": "b"}]}'))
        self.assertTrue(m.has_missing_ids(
            b'{"comments": [{"id": "x", "body": "b", "replies": [{"body": "r"}]}]}'))
        self.assertFalse(m.has_missing_ids(b'{"comments": [{"id": "x", "body": "b"}]}'))
        self.assertFalse(m.has_missing_ids(b"not json"))


class ClaudeTests(unittest.TestCase):
    def test_message_for_passage(self):
        ask = cc.ClaudeAsk("/d/essay.md", "Teh", "x ⟦Teh⟧ y",
                           [cc.AskMessage('Sam "S"', "fix", None)])
        text = cc.message(ask)
        self.assertIn("<passage>\nTeh\n</passage>", text)
        self.assertIn('author="Sam &quot;S&quot;"', text)
        self.assertTrue(text.endswith("Reply to the last message in the thread."))

    def test_message_for_whole_document(self):
        text = cc.message(cc.ClaudeAsk(None, "", "All of it", [cc.AskMessage("A", "thoughts?")]))
        self.assertIn("<document>\nAll of it\n</document>", text)
        self.assertNotIn("/d/", text)   # no file path: Claude has no file access

    def test_parse_structured(self):
        out = json.dumps({"type": "result", "subtype": "success", "is_error": False,
                          "structured_output": {"answer": "Yes.", "suggestion": "The",
                                                "sources": [{"title": "", "url": "https://x.org"}]}})
        a = cc.parse(out, "", 0)
        self.assertEqual(a.suggestion, "The")
        self.assertEqual(a.reply_body, "Yes.\n\nSources: [https://x.org](https://x.org)")

    def test_parse_fallbacks_and_errors(self):
        self.assertEqual(cc.parse(json.dumps({"subtype": "success", "result": "plain"}), "", 0).answer, "plain")
        with self.assertRaises(cc.ClaudeError):
            cc.parse(json.dumps({"is_error": True, "result": "Not logged in"}), "", 1)
        with self.assertRaises(cc.ClaudeError):
            cc.parse("garbage", "boom", 1)

    def test_arguments_allow_only_the_web(self):
        args = cc.arguments()
        self.assertEqual(args[args.index("--tools") + 1], "WebSearch,WebFetch")
        self.assertEqual(args[args.index("--allowedTools") + 1], "WebSearch,WebFetch")
        self.assertIn("dontAsk", args)
        json.loads(args[args.index("--json-schema") + 1])

    def test_review_prompt(self):
        text = cc.review_prompt("respond", "/d/e.md", "/d/e.md.comments.json")
        self.assertIn("Comments file: /d/e.md.comments.json", text)
        self.assertIn('"replies" array', text)

    def test_review_prompt_ids_are_fresh(self):
        a = cc.review_prompt("review", "/d/e.md", "/d/e.md.comments.json")
        b = cc.review_prompt("review", "/d/e.md", "/d/e.md.comments.json")
        self.assertNotIn('"id": "claude-1"', a)
        self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main()
