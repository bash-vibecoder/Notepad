# Native Linux edition — AnoteP 1.4.0

The Linux packages contain a native GTK editor, the bundled GtkSourceView
editing engine and the shared file-fidelity/recovery code. They do not bundle
Electron, Chromium, Node.js or a browser engine. Each package stays below
20 MiB and includes x86-64 and ARM64 editing libraries plus 169 language definitions.

The Debian control file intentionally has no `Depends` field, so `dpkg -i`
does not ask to download anything. GTK 3 and PyGObject are supplied by the
Linux desktop; GtkSourceView is bundled, so its syntax and editing features
need no extra package. WebKitGTK is not used.

## Debian / Ubuntu installation

```sh
sudo dpkg -i AnoteP-1.4.0-linux.deb
anotep
```

The package makes no network requests. Removing it does not remove the profile
or documents in `~/.config/AnoteP/`.

## Portable archive

```sh
tar -xf AnoteP-1.4.0-linux-portable.tar.xz
./AnoteP-1.4.0/anotep
```

The portable launcher keeps recovery in `AnoteP-1.4.0/profile/` by default.
Use `./anotep --profile /path/to/profile` to select another profile.
Launching AnoteP again opens files as tabs in the running window for that profile.
An already open file selects its existing tab. Separate profiles keep separate windows.

## Features and offline operation

The native host provides tabs, scratch documents, local open/save and folder
search, clipboard, syntax highlighting, automatic language detection, undo/redo,
completion, bookmarks, folding, split views, line transforms, regex find/replace,
macro recording/playback, encoding and line-ending preservation, external-change
checks, zoom, word wrap, dark theme and durable unsaved-work recovery. Files are
only written after an explicit Save action. There is no browser view, network
client, remote navigation or runtime downloader.

Zoom uses `Ctrl++` or `Ctrl+=`, `Ctrl+-` and `Ctrl+0` (keypad plus/minus also work).
Use `Ctrl+Tab` / `Ctrl+Shift+Tab` to switch tabs and `Ctrl+Y` or `Ctrl+Shift+Z` to redo.

## Build and verify

Building needs Python 3 and `dpkg-deb`; npm is not needed:

```sh
python3 -m unittest discover -s native/linux -p 'test_*.py' -v
python3 native/linux/build.py
```

Output is under `release/`: `.deb`, portable `.tar.xz` and checksums. The
archive is normalized with `SOURCE_DATE_EPOCH` for reproducible builds.

For a GUI smoke test on a headless machine, use GTK plus `xvfb` if available:

```sh
xvfb-run -a python3 native/linux/smoke-test.py
dbus-run-session -- xvfb-run -a python3 native/linux/interaction-test.py
```

The interaction checks use `xdotool` to send real X11 keyboard events and verify
that later launches forward files to the original window.

Original host code/artwork: MIT.
