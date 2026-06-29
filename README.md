# Pilcrow ¶

**A calm, distraction-free Markdown editor** — a personalized fork of
[Apostrophe](https://gitlab.gnome.org/World/apostrophe) (GTK4 / libadwaita,
Python). Pilcrow keeps Apostrophe's clean writing surface and adds a handful of
quality-of-life features for focused, comfortable writing.

![Pilcrow](screenshots/main.png)

## Features added on top of Apostrophe

- **Color themes** — six soft palettes (Lavender mist, Periwinkle, Soft sky, Soft
  apricot, Warm sand, Sage) plus White/Dark/System, a "Pick your color" window,
  and up to two favourites pinned to the main menu. Sepia is the default.
- **Per-script fonts** — independently choose a Latin font and a CJK font; both
  the editor and the preview render each script in its chosen font automatically
  (bundled: Lora, Shantell Sans, Noto Sans SC / Source Han Sans, Ma Shan Zheng).
- **Bionic reading** — an optional preview toggle that emphasizes the leading part
  of each word to aid reading.
- **Adjustable column width** — set the editor's characters-per-line in Preferences;
  the preview scales to match.
- **Pomodoro timer** — a minimalist countdown in the header bar with a small
  popover (focus / break cycle, notifications).
- **Background sounds** — three header-bar icons (piano / nature / your own music)
  driving one ambient player; pauses with the Pomodoro timer, takes over with calm
  music during breaks; triple-click an icon for a volume slider.

Everything Apostrophe already does — live preview, spellchecking, statistics, and
export to PDF, Word/LibreOffice, LaTeX and HTML slideshows — still works.

See [`CHANGES-fork.md`](CHANGES-fork.md) for the full, file-by-file list of changes.

## Install (Linux)

Pilcrow is distributed as a single-file **Flatpak bundle**.

1. Make sure you have Flatpak and the Flathub remote
   ([setup guide](https://flatpak.org/setup/)):
   ```bash
   flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
   ```
2. Download **`Pilcrow.flatpak`** from the
   [latest release](https://github.com/wu-xiaohan/pilcrow/releases/latest).
3. Install and run:
   ```bash
   flatpak install --user ./Pilcrow.flatpak
   flatpak run org.gnome.gitlab.somas.Apostrophe
   ```
   The GNOME runtime it needs is pulled automatically from Flathub on first install.

> Pilcrow keeps Apostrophe's application id, so it occupies the same slot as
> upstream Apostrophe — install one or the other.

> Linux only. Pilcrow is a GTK4 / libadwaita / WebKitGTK app and is not packaged
> for other platforms.

## Build from source (Flatpak)

```bash
git clone https://github.com/wu-xiaohan/pilcrow
cd pilcrow/build-aux/flatpak
flatpak install flathub org.flatpak.Builder
flatpak run org.flatpak.Builder --force-clean --user --install-deps-from=flathub \
  --install _build org.gnome.gitlab.somas.Apostrophe.json
```

To produce a redistributable bundle instead of installing:

```bash
flatpak run org.flatpak.Builder --force-clean --user --install-deps-from=flathub \
  --repo=repo _build org.gnome.gitlab.somas.Apostrophe.json
flatpak build-bundle repo Pilcrow.flatpak org.gnome.gitlab.somas.Apostrophe \
  --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo
```

## Credits

Pilcrow is a fork of **Apostrophe**, created by **Wolf Vollprecht** and developed
and maintained by **Manuel Genovés** and contributors. All credit for the
underlying editor goes to them — please support the upstream project:
<https://gitlab.gnome.org/World/apostrophe>.

## License

Pilcrow is licensed under the **GNU General Public License v3.0 or later**
(GPL-3.0+), the same as Apostrophe. See [`LICENSE`](LICENSE).

Bundled assets and their licenses are listed in [`CREDITS.md`](CREDITS.md)
(SIL Open Font License fonts; royalty-free audio).

## A note on AI assistance

Upstream Apostrophe does not accept AI-generated contributions. Pilcrow is an
independent personal fork (it is **not** contributed back upstream); its
modifications were developed with AI assistance. This note is here for
transparency — please do not send Pilcrow's changes to the upstream project.
