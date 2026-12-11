# Fork changes

Personal GPLv3 fork of Apostrophe. Upstream: https://gitlab.gnome.org/World/apostrophe

## Adjustable editor column width (characters per line)

Apostrophe sizes the editor text column to a fixed number of characters per
line (`characters-per-line`, default 66) and centers it, which leaves wide side
margins. Upstream already had the GSettings key and the layout logic wired to
it, but the key was not exposed in the UI. This fork surfaces it so the column
width can be changed at runtime, and makes the change take effect immediately.

Default value is unchanged (66).

### What changed

- `data/ui/Preferences.ui` — added an `AdwSpinRow` ("Characters per Line",
  range 40–160) to the first preferences group.
- `apostrophe/preferences_dialog.py` — added the `characters_per_line_row`
  template child, initialised it from the `characters-per-line` int key, and
  write the value back on change (manual sync because the spin row's value is a
  double and the key is an int).
- `apostrophe/text_view.py` — on `changed::characters-per-line`, re-run
  `update_font_size()` and `_update_horizontal_margin()` so the column resizes
  live instead of only after a window resize or restart.
- `data/org.gnome.gitlab.somas.Apostrophe.gschema.xml` — added a `<range
  min='40' max='160'/>` to the existing `characters-per-line` key (default
  unchanged).
- `data/media/css/web/base.css` — the preview column's hard-coded
  `max-width: 980px` is now `max-width: var(--app-max-width, 980px)`, so the
  preview can be widened too (default unchanged).
- `apostrophe/preview_web_view.py` — inject `--app-max-width` into the preview,
  scaled from `characters-per-line` (66 → the original 980px), re-applied after
  each reload and updated live on the `changed::characters-per-line` signal.

All changes are marked with a `fork change` comment.

## Release build (no development stripes)

The Flatpak manifest built with `-Dprofile=development`, which made libadwaita
draw the diagonal "development build" stripes on the header bar (and caused a
generic app icon / "(Development)" name).

- `build-aux/flatpak/org.gnome.gitlab.somas.Apostrophe.json` — `-Dprofile=development`
  → `-Dprofile=default`.

## Custom color themes + "Pick your color"

Adds six low-contrast light palettes (Lavender mist, Periwinkle, Soft sky, Soft
apricot, Warm sand, Sage) alongside White/Dark/System/Sepia, a picker window,
and up-to-two favourites pinned to the main menu. Sepia is now the default.

- `apostrophe/color_themes.py` (new) — single source of truth: palette colors,
  picker order, favourites limit, and a `shade()` helper.
- `scripts/gen_palette_assets.py` (new) — generates, from `color_themes.py`, the
  per-palette `data/media/css/gtk/style-<id>.css`, `data/styles/<id>.xml`, and
  `data/media/css/web/adwaita-<id>.css` (mirroring the sepia theme).
- `apostrophe/theme_switcher.py` — `defaultThemes` includes the palettes;
  `apply_adw_color_scheme()` + `make_swatch()` helpers; `ThemeSwitcher` redesigned
  to show Sepia + favourites + a "Pick Your Color…" button.
- `apostrophe/color_picker.py` + `data/ui/ColorPicker.ui` (new) — the picker
  dialog (apply on click, star to pin; third pin replaces the oldest, max 2).
- `apostrophe/application.py` — one CSS provider per custom palette; generalized
  `_set_color_scheme` (Adw scheme + provider swap + SourceView scheme); new
  `app.pick_color` action.
- `data/ui/ThemeSwitcher.ui`, `data/media/css/gtk/style.css` (swatch styling),
  `data/apostrophe.gresource.xml`, `data/styles/meson.build`, and the gschema
  (`color-scheme` choices + default `sepia`; new `favourite-colors` key).

All changes are marked with a `fork change` comment.

## Bionic reading (preview)

A view-only toggle that emphasizes the leading fraction of each word in the HTML
preview (fixation points), matching the MIT text-vide algorithm. It never alters
the source markdown, the saved file, or exports.

- `apostrophe/bionic.py` (new) — HTML-aware transform (`html.parser` text-node
  walk): wraps each word's prefix in `<span class="bionic">`, length
  `ceil(len(word) * 0.5)`; handles accented Latin + intra-word apostrophes/
  hyphens; skips `pre`/`code`/`kbd`/`script`/`style` and math (MathML + pandoc
  `class="math"` spans); never touches tags or attribute values.
- `apostrophe/preview_converter.py` — applies `bionic()` to pandoc's HTML before
  it loads into the WebView, gated by the setting (with a comment noting where
  export would hook in).
- `data/media/css/web/base.css` — single `.bionic { font-weight: 700; }` rule
  (shared by all themes via base.css).
- gschema `bionic-reading` (bool, default false); `Settings.create_action` gives
  a checkable `app.bionic-reading` action (accel `Ctrl+Shift+B`), added to both
  header-bar menus; `application.on_settings_changed` re-renders via the existing
  `reload_preview` path.

All changes are marked with a `fork change` comment.

## Per-script fonts (editor + preview)

Independently choose a Latin/English font and a CJK/Chinese font; both the
GtkSourceView editor and the WebKitGTK preview render each script in its chosen
font automatically (Latin-first font stack, since CJK fonts carry Latin glyphs).
One pair of settings drives both surfaces; Default+Default is identical to before.

- `data/fonts/` (new) — bundled OFL fonts + licenses: **Lora**, **Shantell Sans**,
  **Noto Sans SC** (= Source Han Sans SC subset), **Ma Shan Zheng**; installed to
  `<datadir>/fonts` via `data/meson.build` so fontconfig resolves them by family
  (the manifest already runs `fc-cache` on `/app/share/fonts`). No network at runtime.
- `apostrophe/fonts.py` (new) — registry (id/label/family token) + `font_stack()`
  builder shared by both surfaces (Latin → CJK → theme family → fallback).
- gschema `font-latin` / `font-cjk` (string, default `default`).
- Editor: a dynamic CssProvider on `.apostrophe-editor` at `PRIORITY_USER`
  (`application._update_editor_font`), theme font `'Fira Mono'`/monospace; skipped
  when both Default. Pango honours the CJK family during per-glyph fallback, so no
  GtkTextTag fallback was needed; syntax highlighting (weight/style only) is unaffected.
- Preview: `base.css` body uses `var(--app-font-family, …)`, injected in
  `preview_web_view._apply_preview_font` (theme font `'Fira Sans'`/sans-serif),
  re-applied on each (re)load.
- Preferences: a "Fonts" group with two `AdwComboRow`s (Latin, CJK).
- Live refresh via the existing `reload_preview` path; selections persist.
- Export note: exports use the theme's default font (the per-script stack is applied
  at render time to the live preview); to extend bionic/fonts to exports, bake the
  stack into the export CSS in `export_dialog.py`.

All changes are marked with a `fork change` comment.

## Minimalist Pomodoro timer

A self-contained, ignorable Pomodoro timer, isolated from the rendering/font/
bionic code. The only always-present UI is a compact MM:SS display in the header
bar; all controls live in its popover; phase changes fire a quiet notification.

- `apostrophe/pomodoro.py` (new) — `PomodoroTimer` state machine (Focus → short/
  long break, long every Nth focus) driven by a **monotonic clock** (end-time +
  `timeout_add_seconds`, no drift; pause stores remaining); `PomodoroButton`
  header widget (icon + countdown) with a popover (phase label, session dots,
  Start/Pause + Reset + Skip). Ephemeral: resets to idle on launch.
- gschema: `pomodoro-enabled`, `-focus-minutes`, `-short-break-minutes`,
  `-long-break-minutes`, `-cycle-length`, `-auto-start-next`, `-notifications`,
  `-sound`.
- `application.py` — owns the single `PomodoroTimer`; `app.pomodoro_toggle`
  action + `Ctrl+Shift+P`; notifications via `send_notification` (Flatpak/portal
  friendly), silent by default.
- Header bars (`Headerbar.ui`, `HeaderbarNarrow.ui`) host the widget, hidden when
  the feature is disabled; registered via `headerbars.py`.
- Preferences: a "Pomodoro" group (durations + cycle spin rows, four toggles).
- `Shortcuts.ui` lists the start/pause accelerator.

All changes are marked with a `fork change` comment.

## Background sounds (header bar)

Three flat header-bar icon buttons (piano / tree / heart) next to the Pomodoro
timer, driving one shared looping player — only one source plays at a time.
Self-contained; only *reads* the Pomodoro phase signal.

> Note: the GNOME runtime ships **no GTK media backend** (`gtk-4.0/.../media` is
> absent), so `Gtk.MediaFile` silently no-ops. The controller therefore drives a
> single shared **GStreamer `playbin`** (loop = seek-to-0 on EOS) — same
> one-player design, working audio.

- `apostrophe/background_sounds.py` (new) — `BackgroundSounds` controller (shared
  GStreamer playbin; **pauses/resumes with the Pomodoro timer**; triple-click an
  icon for a volume popover; random/next/stop per source; volume + mute; graceful error handling;
  teardown on shutdown; starts silent) and three `BackgroundSoundButton`s with a
  GtkGestureClick single/double disambiguator (single = start/stop after the
  system double-click time; double = next track). Pomodoro **break takeover**:
  saves the pre-break selection, loops bundled break music, dims the icons, then
  restores on focus.
- `data/sounds/` (new) — bundled royalty-free MP3 tracks (`instrument/` piano,
  `nature/` rain/forest/fire, `break-music.mp3`); installed to
  `<pkgdatadir>/sounds`. MP3 decodes via the runtime's `mpg123audiodec`/
  `avdec_mp3`. User uploads live in `$XDG_DATA_HOME/apostrophe/uploaded-sounds/`.
- `data/media/icons/` (new) — `piano/tree/heart-symbolic.svg` (recolor with theme).
- Manifest: added `--socket=pulseaudio` (audio output was missing).
- gschema: `background-sounds-enabled` (b, true), `background-sounds-volume`
  (i, 60).
- `application.py` owns the controller; header bars host the buttons (hidden when
  disabled); active source tinted via `.background-sound-button.active` in style.css.
- Preferences: "Background Sounds" group — enable, volume, and a "Your Music"
  expander with Add (copies the chosen file into the uploads folder) / Remove.

All changes are marked with a `fork change` comment.

### How to revert

Discard the four edits above (`git checkout -- <file>` for each, or
`git revert`/`git reset` the fork commit). No upstream behaviour relies on the
new spin row; removing it returns to upstream's hidden-key behaviour.

To reset just the value at runtime without touching code:

    gsettings reset org.gnome.gitlab.somas.Apostrophe characters-per-line

## Review comments + Ask Claude (ported from Pilcrow for macOS)

A comments sidebar (header-bar speech bubble, main menu → *Comments*, `Ctrl+Alt+C`).
Select text to comment on it or suggest replacement text; with nothing selected, a comment
is on the whole document. Threads support replies, resolve/reopen and one-click
**Accept** for suggestions (undoable). Comments live in a JSON sidecar next to the
document (`essay.md.comments.json`, same format as the macOS app), anchor by quoted text so
they follow edits, and are polled and merged so other tools can add comments live.

Claude can take part two ways: **Review with Claude** copies a prompt for your own Claude
session, which writes comments into the sidecar; **Ask Claude** (✦) runs Claude Code
headless (`claude -p`, Sonnet, web tools only) and adds its answer as a reply with
sources and an optional suggestion. Details in `docs/COMMENTS.md`.

### What changed

- `apostrophe/comments_model.py` (new) — data model, lenient sidecar decoding, quote
  anchoring (edit mapping, resolve with prefix/suffix context), three-way merge. Pure Python.
- `apostrophe/comments_claude.py` (new) — Ask Claude prompt/schema, output parsing, CLI
  lookup, and the `Gio.Subprocess` runner (via `flatpak-spawn --host` inside Flatpak);
  the Review with Claude prompts.
- `apostrophe/comments.py` (new) — `CommentsController` (anchoring on buffer edits,
  highlights via text tags, Accept through the buffer, sidecar save/poll/merge) and
  `CommentsSidebar`.
- `data/ui/Window.ui`, `apostrophe/main_window.py` — sidebar revealer to the right of the
  editor; `win.comments` / `win.add_comment` actions; load/new/save/close hooks.
- `data/ui/Headerbar.ui`, `HeaderbarNarrow.ui` — Comments toggle and menu item.
- `apostrophe/text_view.py` — *Add Comment* in the editor's context menu.
- `apostrophe/preview_web_view.py`, `preview_handler.py` — *Add Comment* on text selected in
  the preview (context menu or `Ctrl+Shift+M`); `comments_model.source_range` finds the
  passage in the Markdown source.
- `apostrophe/application.py`, `data/ui/Shortcuts.ui` — `Ctrl+Alt+C`, `Ctrl+Shift+M`.
- `data/org.gnome.gitlab.somas.Apostrophe.gschema.xml` — `comment-author`, `claude-cli-path`.
- `data/media/icons/pilcrow-{comment,sparkle}-symbolic.svg`, `data/apostrophe.gresource.xml`.
- `data/media/css/gtk/style.css`, `style-dark.css` — sidebar styling.
- Ask Claude in the Flatpak needs `flatpak override --user --talk-name=org.freedesktop.Flatpak
  org.gnome.gitlab.somas.Apostrophe` (not in the manifest: it lifts the sandbox).
- `build-aux/flatpak/…Apostrophe.json` — `IBUS_ENABLE_SYNC_MODE=0`: the runtime's IBus client
  (1.5.32) otherwise handles each key synchronously and calls `PostProcessKeyEvent`, which
  older host daemons (e.g. 1.5.26) lack — one failed D-Bus round-trip per keystroke, laggy typing.
- `tests/test_comments.py` (new) — unit tests (`python3 -m unittest tests.test_comments`).
