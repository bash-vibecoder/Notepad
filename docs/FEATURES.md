# AnoteP platform features

Android and Windows use the shared editor UI under `app/src/main/assets/`.
Linux uses a native GTK host to avoid embedding a browser runtime. Its small
host has a deliberately narrower feature set.

| Feature | Android | Windows | Linux |
| --- | --- | --- | --- |
| Shared UI with 121 bundled CodeMirror modes | Yes | Yes | No |
| Tabs, scratch documents and recovery | Yes | Yes | Yes |
| Menus, toolbar, coding keys and shortcuts | Yes | Yes | Basic native menus and toolbar |
| Undo/redo, folding, bracket matching and completion | Yes | Yes | No |
| Find/replace, regex and local folder search | Yes | Yes | Not yet available |
| Split views and local macros | Yes | Yes | Not yet available |
| Light/dark theme and word wrap | Yes | Yes | Yes |
| BOM encodings and CR/LF line-ending preservation | Yes | Yes | Yes |
| Native local file dialogs and clipboard | Android document provider | Yes | Yes |
| WebKit/Chromium runtime | System WebView | System WebView2 | None |
| Install-time package dependencies | None | WebView2 runtime installed separately | None declared in `.deb` |

The Linux `.deb` deliberately has no `Depends` field, so `dpkg -i` does not
request additional packages. The program still uses Python 3, PyGObject and
GTK 3 supplied by the desktop system. It does not bundle those platform
libraries. A fully self-contained Linux package that includes a complete
desktop runtime would be much larger than this native app package.

## Windows native source

`native/windows` retains the historical native AnoteP 1.2.x build based on
Notepad++ and Scintilla. It is separate from the current Windows WebView2 host.
Notepad++ itself uses Win32 and Scintilla rather than a web browser; the Windows
operating system supplies Win32. Its native Windows sources cannot be compiled
as a Linux application because the host UI is Windows-specific.

## Limits

The Linux GTK host is an independent native implementation, not a port of the
Android/Windows JavaScript interface or the old Notepad++ UI. It currently
provides local text editing, tabs, open/save, clipboard, encoding and line-ending
handling, external-change checks, command-line file opening and recovery. The
Linux package has no network client or browser component.

`VERSION` remains the release version used by the existing Windows and Android
packages. Rebuilding Android with a different version is not part of the Linux
host change.
