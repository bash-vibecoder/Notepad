# Native Linux edition — AnoteP 1.4.0

The Linux packages contain a small native GTK text editor and the shared file
fidelity/recovery code. They do not bundle Electron, Chromium, Node.js or a
browser engine. Both packages stay below 1 MiB and run on x86-64 and ARM64.

The Debian control file intentionally has no `Depends` field, so `dpkg -i`
does not ask to download anything. The host uses GTK 3 and PyGObject supplied
by a normal Linux desktop; if those libraries are absent, the launcher reports
the missing runtime. WebKitGTK is not used or required.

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

## Features and offline operation

The native host provides tabs, local open/save dialogs, clipboard operations,
word wrap, light/dark theme, encoding and line-ending preservation,
external-change checks, command-line file opening and durable unsaved-work
recovery. Files are only written after an explicit Save action. There is no
browser view, network client, remote navigation or runtime downloader.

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
```

Original host code/artwork: MIT.
