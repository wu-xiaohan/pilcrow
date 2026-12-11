# Review comments

Pilcrow keeps a document's review comments in a JSON file next to it:

```
essay.md
essay.md.comments.json
```

The Markdown itself never contains comment markup, so previews and exports stay clean.
The format is the same as in Pilcrow for macOS, so either app can open the other's comments.

## Using comments

- **Show the sidebar** with the speech-bubble button in the header bar, *Comments* in the
  main menu, or **Ctrl+Alt+C**.
- **Comment on a passage**: select it, then type in the sidebar's box (or right-click →
  *Add Comment*, or **Ctrl+Shift+M**, which also selects the word at the caret). **Ctrl+Enter**
  posts.
- **Comment on the whole document**: with nothing selected, the box says *On the whole
  document*. These comments are pinned at the top of the list.
- **Suggest an edit**: turn on *Suggest Edit* and type the replacement. Anyone can then click
  **Accept** to swap it in. **Ctrl+Z** undoes it.
- **Reply, resolve, reopen, delete**: click a comment to make it active (its text is
  highlighted more strongly) and reply under it. Use ✓ to resolve and the ⋮ menu to copy
  or delete. Right-click a reply to delete it. *Open* / *Resolved* switches which comments
  are listed and highlighted.
- **Your name**: set it in *Commenting as* at the top of the sidebar.

Pilcrow reads the comments file when the document opens and checks it about once a second
while the document is open, so other tools can add comments live. Untitled documents keep
their comments in memory until the first save. Save As carries them over to the new file.

## Shape

```json
{
  "version": 1,
  "comments": [
    {
      "id": "claude-1",
      "author": "Claude",
      "createdAt": "2026-12-10T09:30:00Z",
      "quote": "Teh best paragraphs",
      "body": "Typo.",
      "suggestion": "The best paragraphs",
      "resolved": false,
      "replies": [
        {
          "id": "r1",
          "author": "Sam",
          "createdAt": "2026-12-10T09:35:00Z",
          "body": "Good catch",
          "suggestion": null
        }
      ]
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `id` | Any unique string. If it's missing, Pilcrow derives a stable one from the content. |
| `author` | Who wrote it. Names starting with "Claude" get Claude's mark in the sidebar. |
| `createdAt` | ISO 8601 time (optional). |
| `quote` | The exact document text the comment is attached to. `""` means the whole document. |
| `prefix`, `suffix` | Optional text just before and after the quote. Used to pick the right occurrence when the quote appears more than once. Pilcrow fills these in when it saves. |
| `body` | The comment or request. |
| `suggestion` | Optional replacement for `quote`. **Accept** swaps the quoted text for it. `""` suggests deleting the quote. |
| `resolved` | `true` once accepted or dismissed. |
| `replies` | A thread of `{id, author, createdAt, body, suggestion}`. A reply's `suggestion` also replaces the parent comment's `quote`. |

Pilcrow also writes an `about` string that describes the file for anyone who opens it.

## Anchoring

Comments anchor by **text, not offsets**:

- On load, Pilcrow looks for `quote` in the document: first an exact match, then one that
  ignores differences in whitespace and line breaks. If it occurs more than once,
  `prefix`/`suffix` decide which occurrence.
- While you edit, each comment's range follows the text: typing elsewhere shifts it, typing
  inside it extends it, replacing exactly the commented text keeps the comment on the new
  text, and Pilcrow keeps `quote` up to date.
- If the quoted text is deleted, the comment stays in the sidebar, marked *no longer in the
  document*. If the text comes back (undo, for example), the comment re-attaches to it.

So that a quote can be found, it should be copied exactly from the Markdown source,
including syntax like `**` and `[text](url)`, and be long enough to be unique.

## Editing rules for tools

- Don't edit the Markdown file to leave a comment; write only to the comments file.
- Keep existing entries and add new ones. To retire a comment, set `"resolved": true`
  rather than removing it: if an entry disappears from disk, Pilcrow assumes the writer was
  working from a stale copy and keeps its own copy.
- Unknown fields are ignored. Malformed JSON is reported in the sidebar, and Pilcrow won't
  overwrite the file until it parses again.
- When both Pilcrow and another tool change the file, Pilcrow merges by `id`. Changes made
  on one side win per field, and replies from both sides are kept.

## Claude

**Review with Claude** (bottom of the sidebar) copies a prompt for your own Claude session
with file access, such as Claude Code. Claude then writes review comments, or replies to
yours, into the comments file, and they appear in the sidebar as it works. The document
must be saved first.

**Ask Claude** on a comment (✦) runs Claude Code headless (`claude -p`) in an empty
folder of its own (under `~/.cache/pilcrow-claude`, removed afterwards). It uses the account you're signed in to with `claude`, so there's no API key, and
it runs with:

- `--model sonnet`, the latest Sonnet: quick and light on your plan's usage. Change
  `MODEL` in `apostrophe/comments_claude.py` to use another model;
- tools limited to `WebSearch, WebFetch` and `--permission-mode dontAsk`, so it can
  research but can't read or edit files or run commands. Everything it needs from the
  document is in the message. A document can contain text written to steer Claude (a
  downloaded file, say); with no file access, there's nothing local such text could make it
  read and send out;
- `--json-schema`, so the reply comes back as `{answer, suggestion?, sources?}`. Pilcrow
  adds it to the thread as a reply from "Claude", with the sources as links;
- `--append-system-prompt` with the answering style: lead with the answer, keep it short
  and well written, verify facts against sources and re-check before replying, and make a
  suggestion fit in place. The text is `SYSTEM_PROMPT` in `apostrophe/comments_claude.py`;
  edit it there to change how Claude answers;
- `--strict-mcp-config`, `--setting-sources user` and `--no-session-persistence`: no MCP
  servers, no project settings from the document's folder, and no saved session;
- a five-minute time limit. **Cancel** stops it at any time.

For a comment on a passage, the message includes the passage and about 700 characters on
each side. For a whole-document comment, it includes the editor's current text, which may
be newer than the saved file, up to 60,000 characters (cut at a line break). Claude is
told not to return a `suggestion` for these, and Pilcrow drops one if it does.

Pilcrow looks for `claude` in `~/.local/bin`, `~/.claude/local`, `/usr/local/bin`,
`/usr/bin`, `~/.npm-global/bin`, `~/.bun/bin`, then your `PATH` and your login shell's
`PATH`. To point it somewhere else:

```sh
gsettings set org.gnome.gitlab.somas.Apostrophe claude-cli-path /path/to/claude
# Flatpak:
flatpak run --command=gsettings org.gnome.gitlab.somas.Apostrophe set \
  org.gnome.gitlab.somas.Apostrophe claude-cli-path /path/to/claude
```

**Flatpak:** Claude Code is installed on the host, so the Flatpak runs it with
`flatpak-spawn --host`. That needs the `--talk-name=org.freedesktop.Flatpak` permission.
The manifest doesn't grant it, since it lets the app run any command on the host and so
lifts the sandbox; turn it on only if you use Ask Claude:

```sh
flatpak override --user --talk-name=org.freedesktop.Flatpak org.gnome.gitlab.somas.Apostrophe
```

Ask Claude then runs `claude` on your host system, outside the sandbox, with the tool
limits above.
