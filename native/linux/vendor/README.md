# Bundled Linux editor library notices

GtkSourceView 4.8.4 is distributed under LGPL-2.1-or-later. Its original
language specifications and styles are included in `gtksourceview-4/`; see
`COPYING-GtkSourceView` and `LGPL-2.1`. The GtkSourceView ELF library and
GObject introspection type descriptions are installed for x86-64 and ARM64.

libxml2 2.13.9 is distributed under the MIT license, see `COPYING-libxml2`.
The native ELF libraries are optimized for size with `-Os` and built without
Python, ICU, HTTP, FTP, XZ or Zlib support against the Debian 12 GNU libc
baseline. Both original source archives are provided in `source/`, with
SHA-256 hashes in `source/SHA256SUMS`.

Build provenance: `libgtksourceview-4-0` and `gir1.2-gtksource-4` 4.8.4-4,
`libgtksourceview-4-common` 4.8.4-4, and libxml2 2.13.9. The GtkSourceView
engine dynamically links the Linux desktop's GLib, GObject, GIO, GTK 3,
Pango, Cairo, FriBidi, zlib and system C library.
