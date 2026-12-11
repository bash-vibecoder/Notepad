"""Load the bundled editing library without installing a system package."""
import ctypes
import os
from pathlib import Path
import platform

HERE = Path(__file__).resolve().parent


def load():
    if 'GtkSource' in globals():
        return
    global Gdk, Gio, GLib, Gtk, GtkSource, Pango
    machine = platform.machine().lower()
    arch = {'x86_64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(machine, machine)
    library = HERE / 'vendor' / arch
    if not library.is_dir():
        raise SystemExit('This AnoteP build supports x86-64 and ARM64 Linux desktops.')
    # Set this before importing gi: its repository search path is initialized once.
    os.environ['GI_TYPELIB_PATH'] = str(library) + os.pathsep + os.environ.get('GI_TYPELIB_PATH', '')
    try:
        ctypes.CDLL(str(library / 'libxml2.so.2'), mode=ctypes.RTLD_GLOBAL)
        ctypes.CDLL(str(library / 'libgtksourceview-4.so.0'), mode=ctypes.RTLD_GLOBAL)
        import gi
        gi.require_version('Gtk', '3.0')
        gi.require_version('Gdk', '3.0')
        gi.require_version('GtkSource', '4')
        from gi.repository import Gdk, Gio, GLib, Gtk, GtkSource, Pango
    except (ImportError, ValueError, OSError) as error:
        raise SystemExit('AnoteP needs the desktop GTK 3/PyGObject runtime. ' + str(error)) from None
    GtkSource.LanguageManager.get_default().set_search_path([str(HERE / 'vendor/gtksourceview-4/language-specs')])
    GtkSource.StyleSchemeManager.get_default().set_search_path([str(HERE / 'vendor/gtksourceview-4/styles')])
