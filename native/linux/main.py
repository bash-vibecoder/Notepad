#!/usr/bin/python3
"""Small native GTK host for AnoteP's offline Linux editor.

The Linux build uses a bundled GtkSourceView instead of an embedded browser.
That keeps the application local and removes the WebKitGTK runtime entirely.
The editor keeps document data in the process, uses core.py for file fidelity,
and writes the same recovery JSON shape as the other AnoteP hosts.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time

import core
import gui
from editor_tools import EditorTools

from version import VERSION

HERE = Path(__file__).resolve().parent


def load_gui():
    """Load only the GTK bindings used by the native editor."""
    global Gdk, Gio, GLib, Gtk, GtkSource, Pango
    gui.load()
    Gdk, GLib, Gtk, GtkSource, Pango = gui.Gdk, gui.GLib, gui.Gtk, gui.GtkSource, gui.Pango
    Gio = gui.Gio
    import editor_tools
    editor_tools.bind_gui()


def _text(buffer):
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)


class Document:
    def __init__(self, editor, data=None):
        data = data or {}
        self.editor = editor
        self.id = data.get('id') or 'doc-' + str(time.time_ns())
        self.name = str(data.get('name') or 'new 1')
        self.uri = str(data.get('uri') or '')
        self.encoding = data.get('encoding') or 'UTF-8'
        self.eol = data.get('eol') or 'CRLF'
        self.fingerprint = data.get('fingerprint') or ''
        self.initial_dirty = bool(data.get('dirty'))
        self.buffer = GtkSource.Buffer()
        self.buffer.begin_not_undoable_action()
        self.buffer.set_text(core.normalize(str(data.get('text') or '')))
        self.buffer.end_not_undoable_action()
        self.buffer.set_max_undo_levels(200)
        self.buffer.set_modified(self.initial_dirty)
        self.clean_encoding, self.clean_eol = self.encoding, self.eol
        self.language = data.get('language', '')
        self.buffer.set_highlight_matching_brackets(True)
        self.buffer.connect('insert-text', editor.record_insertion, self)
        self.buffer.connect('delete-range', editor.record_deletion, self)
        self.buffer.connect('modified-changed', self.changed)
        self.buffer.connect('changed', self.text_changed)
        self.view = GtkSource.View.new_with_buffer(self.buffer)
        self.view.set_monospace(True)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if editor.settings.get('wrap') else Gtk.WrapMode.NONE)
        self.view.set_left_margin(12)
        self.view.set_right_margin(12)
        self.view.set_top_margin(6)
        self.view.set_bottom_margin(20)
        self.view.set_accepts_tab(True)
        self.view.connect('move-cursor', self.cursor_changed)
        self.view.connect('button-release-event', self.cursor_changed)
        self.view.connect('key-release-event', self.cursor_changed)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroller.add(self.view)
        self.host = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.host.set_wide_handle(True)
        self.host.pack1(self.scroller, True, False)
        self.clone = None
        self.folds = []
        self.fold_tag = self.buffer.create_tag('folded', invisible=True)
        self.completion = GtkSource.CompletionWords.new('Words in this document', None)
        self.completion.register(self.buffer)
        self.view.get_completion().add_provider(self.completion)
        self.buffer.connect('mark-set', lambda *_: editor.update_status())
        self.view.connect('key-press-event', editor.editor_keypress, self)
        self.view.connect('focus-in-event', lambda *_: editor.focus_document(self, self.view))
        for line in data.get('bookmarks', []):
            if isinstance(line, int) and 0 <= line < self.buffer.get_line_count():
                self.buffer.create_source_mark(None, 'bookmark', self.buffer.get_iter_at_line(line))
        editor.apply_document_settings(self)
        editor.detect_language(self)
        cursor = data.get('cursor', {})
        if isinstance(cursor, dict):
            iterator = self.buffer.get_iter_at_line(max(0, min(self.buffer.get_line_count()-1, int(cursor.get('line', 0)))))
            end = iterator.copy(); end.forward_to_line_end()
            iterator.forward_chars(min(end.get_line_offset(), max(0, int(cursor.get('ch', 0)))))
            self.buffer.place_cursor(iterator)

    def text_changed(self, *_):
        self.editor.detect_language(self)
        self.changed()

    def changed(self, *_):
        if self.editor.loading:
            return
        self.editor.render_tabs()
        self.editor.update_status()
        self.editor.schedule_recovery()

    def cursor_changed(self, *_):
        self.editor.update_status()
        return False

    def dirty(self):
        return (self.initial_dirty or self.buffer.get_modified()
                or self.encoding != self.clean_encoding or self.eol != self.clean_eol)

    def text(self):
        return _text(self.buffer)

    def mark_clean(self):
        self.initial_dirty = False
        self.clean_encoding, self.clean_eol = self.encoding, self.eol
        self.buffer.set_modified(False)


class Editor(EditorTools):
    def __init__(self, assets, profile, paths=()):
        self.assets = Path(assets).resolve()
        self.profile = Path(profile).resolve()
        self.workspace = self.profile / 'workspace.json'
        self.paths = list(paths)
        self.documents = []
        self.active = None
        self.loading = True
        self.closing = False
        self.recovery_source = None
        self.recovery_started = None
        self.settings = {'dark': False, 'fontSize': 14, 'tabSize': 4,
                         'indentWithTabs': True, 'wrap': False,
                         'lineNumbers': True, 'folderUri': '', 'folderName': '',
                         'language': '', 'searchRegex': False, 'whitespace': False,
                         'activeLine': True, 'autoClose': True, 'autocomplete': False,
                         'macro': [], 'recent': []}
        self.recording = False
        self.macro = []
        self.replaying = False
        self.focused_view = None
        self.window = Gtk.Window(title='AnoteP')
        self.window.set_default_size(1100, 760)
        self.window.set_size_request(640, 420)
        self.window.set_wmclass('anotep', 'AnoteP')
        icon = self.assets / 'icon.svg'
        if icon.is_file():
            try:
                self.window.set_icon_from_file(str(icon))
            except Exception:
                pass
        self.window.connect('delete-event', self.close)
        self.build_ui()
        self.restore()
        self.loading = False
        self.apply_settings()
        if self.settings.get('folderUri'):
            try: self.load_folder(self.settings['folderUri'])
            except (OSError, ValueError): self.settings['folderUri'] = ''
        self.window.connect('destroy', self.destroyed)
        for path in self.paths[:30]:
            try:
                self.open_document(Path(path).absolute().as_uri())
            except (OSError, ValueError) as error:
                self.show_error(str(error))

    def build_ui(self):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(root)
        title = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title.set_margin_start(10); title.set_margin_end(10); title.set_margin_top(6); title.set_margin_bottom(6)
        brand = Gtk.Label()
        brand.set_markup('<b>AnoteP</b>')
        title.pack_start(brand, False, False, 0)
        self.title_label = Gtk.Label(label='Offline text editor')
        self.title_label.set_xalign(0)
        title.pack_start(self.title_label, True, True, 0)
        offline = Gtk.Label(label='● Offline')
        offline.get_style_context().add_class('dim-label')
        title.pack_end(offline, False, False, 0)
        root.pack_start(title, False, False, 0)
        self.menu_bar = self.menu()
        root.pack_start(self.menu_bar, False, False, 0)
        self.toolbar = self.build_toolbar()
        root.pack_start(self.toolbar, False, False, 0)
        self.search_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        search_row = Gtk.Box(spacing=6)
        self.search_bar.pack_start(search_row, False, False, 0)
        self.search_entry = Gtk.Entry(); self.search_entry.set_placeholder_text('Find in current document')
        self.search_entry.connect('activate', lambda *_: self.find_next())
        search_row.pack_start(self.search_entry, True, True, 0)
        self.replace_row = Gtk.Box(spacing=6)
        self.search_bar.pack_start(self.replace_row, False, False, 0)
        self.replace_entry = Gtk.Entry(); self.replace_entry.set_placeholder_text('Replace with')
        self.replace_row.pack_start(self.replace_entry, True, True, 0)
        for label, callback, row in (('Previous', lambda *_: self.find_next(True), search_row), ('Next', lambda *_: self.find_next(), search_row),
                                ('Replace', self.replace_one, self.replace_row), ('Replace all', self.replace_all, self.replace_row),
                                ('Close', lambda *_: self.search_bar.hide(), search_row)):
            button = Gtk.Button(label=label); button.connect('clicked', callback)
            row.pack_start(button, False, False, 0)
        self.search_options = Gtk.Box(spacing=8)
        for key, label in [('searchRegex', 'Regex'), ('searchCase', 'Match case'), ('searchWord', 'Whole word')]:
            button = Gtk.CheckButton(label=label)
            button.connect('toggled', lambda item, setting=key: self.set_search_option(setting, item.get_active()))
            self.search_options.pack_start(button, False, False, 0)
        self.search_bar.pack_start(self.search_options, False, False, 0)
        self.search_bar.hide()
        self.search_bar.set_no_show_all(True)
        root.pack_start(self.search_bar, False, False, 4)
        self.main_pane = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.main_pane.set_wide_handle(True)
        self.folder_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        folder_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        choose = Gtk.Button(label='Open folder'); choose.connect('clicked', self.choose_folder)
        scan = Gtk.Button(label='Search files'); scan.connect('clicked', self.find_in_files)
        folder_buttons.pack_start(choose, True, True, 0); folder_buttons.pack_start(scan, True, True, 0)
        self.folder_panel.pack_start(folder_buttons, False, False, 0)
        self.folder_tree = Gtk.TreeStore(str, str, bool)
        self.folder_view = Gtk.TreeView(model=self.folder_tree)
        self.folder_view.append_column(Gtk.TreeViewColumn('Local files', Gtk.CellRendererText(), text=0))
        self.folder_view.connect('row-activated', self.folder_row_activated)
        self.folder_scroll = Gtk.ScrolledWindow(); self.folder_scroll.set_size_request(210, -1)
        self.folder_scroll.add(self.folder_view)
        self.folder_panel.pack_start(self.folder_scroll, True, True, 0)
        self.folder_panel.set_no_show_all(True)
        self.main_pane.pack1(self.folder_panel, False, False)
        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        self.notebook.set_tab_pos(Gtk.PositionType.TOP)
        self.notebook.connect('switch-page', self.switched)
        self.notebook.connect('page-reordered', self.reordered)
        self.main_pane.pack2(self.notebook, True, False)
        root.pack_start(self.main_pane, True, True, 0)
        self.status = Gtk.Label()
        self.status.set_xalign(0)
        self.status.set_margin_start(8); self.status.set_margin_end(8); self.status.set_margin_top(4); self.status.set_margin_bottom(4)
        root.pack_start(self.status, False, False, 0)
        self.install_accelerators()
        self.window.connect('key-press-event', self.window_keypress)

    def menu(self):
        bar = Gtk.MenuBar()
        file_menu = Gtk.Menu(); file_item = Gtk.MenuItem(label='File'); file_item.set_submenu(file_menu)
        self.menu_action(file_menu, 'New', self.new_document, '<Ctrl>N')
        self.menu_action(file_menu, 'Open…', self.open_picker, '<Ctrl>O')
        self.menu_action(file_menu, 'Open folder as workspace…', self.choose_folder, '<Ctrl><Shift>O')
        self.menu_action(file_menu, 'Save', lambda *_: self.save_current(), '<Ctrl>S')
        self.menu_action(file_menu, 'Save As…', lambda *_: self.save_current(True), '<Ctrl><Shift>S')
        self.menu_action(file_menu, 'Save All', self.save_all, '<Ctrl><Alt>S')
        self.menu_action(file_menu, 'Close', self.close_current, '<Ctrl>W')
        self.menu_action(file_menu, 'Reload from disk', self.reload_current)
        self.menu_action(file_menu, 'Reload with another encoding…', self.reload_encoding)
        self.menu_action(file_menu, 'Recent files…', self.show_recent)
        file_menu.append(Gtk.SeparatorMenuItem())
        self.menu_action(file_menu, 'Quit', lambda *_: self.close(), '<Ctrl>Q')
        bar.append(file_item)
        edit_menu = Gtk.Menu(); edit_item = Gtk.MenuItem(label='Edit'); edit_item.set_submenu(edit_menu)
        self.menu_action(edit_menu, 'Cut', lambda *_: self.clipboard('cut-clipboard'), '<Ctrl>X')
        self.menu_action(edit_menu, 'Copy', lambda *_: self.clipboard('copy-clipboard'), '<Ctrl>C')
        self.menu_action(edit_menu, 'Paste', lambda *_: self.clipboard('paste-clipboard'), '<Ctrl>V')
        self.menu_action(edit_menu, 'Select All', lambda *_: self.select_all(), '<Ctrl>A')
        self.menu_action(edit_menu, 'Undo', self.undo, '<Ctrl>Z')
        self.menu_action(edit_menu, 'Redo', self.redo, '<Ctrl>Y', ('<Ctrl><Shift>Z',))
        self.menu_action(edit_menu, 'Find', self.show_search, '<Ctrl>F')
        self.menu_action(edit_menu, 'Replace', lambda *_: self.show_search(replace=True), '<Ctrl>H')
        self.menu_action(edit_menu, 'Go to line…', self.goto_line, '<Ctrl>G')
        edit_menu.append(Gtk.SeparatorMenuItem())
        self.menu_action(edit_menu, 'Duplicate line', self.duplicate_line, '<Ctrl>D')
        self.menu_action(edit_menu, 'Join lines', self.join_lines, '<Ctrl>J')
        self.menu_action(edit_menu, 'Toggle bookmark', self.toggle_bookmark, '<Ctrl>F2')
        self.menu_action(edit_menu, 'Next bookmark', lambda *_: self.jump_bookmark(), 'F2')
        self.menu_action(edit_menu, 'Previous bookmark', lambda *_: self.jump_bookmark(True), '<Shift>F2')
        self.menu_action(edit_menu, 'Uppercase selection', lambda *_: self.transform_text(str.upper))
        self.menu_action(edit_menu, 'Lowercase selection', lambda *_: self.transform_text(str.lower))
        self.menu_action(edit_menu, 'Sort lines', self.sort_lines)
        self.menu_action(edit_menu, 'Sort lines descending', lambda *_: self.sort_lines(reverse=True))
        self.menu_action(edit_menu, 'Remove duplicate lines', self.unique_lines)
        self.menu_action(edit_menu, 'Trim trailing spaces', self.trim_lines)
        self.menu_action(edit_menu, 'Delete line', self.delete_lines, '<Ctrl><Shift>L')
        self.menu_action(edit_menu, 'Move lines up', lambda *_: self.move_lines(-1), '<Alt>Up')
        self.menu_action(edit_menu, 'Move lines down', lambda *_: self.move_lines(1), '<Alt>Down')
        self.menu_action(edit_menu, 'Indent', lambda *_: self.indent_lines())
        self.menu_action(edit_menu, 'Outdent', lambda *_: self.indent_lines(True))
        self.menu_action(edit_menu, 'Toggle line comment', self.toggle_comment, '<Ctrl>slash')
        self.menu_action(edit_menu, 'Convert tabs to spaces', self.tabs_to_spaces)
        self.menu_action(edit_menu, 'Word completion', self.complete, '<Ctrl>space')
        self.menu_action(edit_menu, 'Find in all open tabs', self.find_in_tabs)
        bar.append(edit_item)
        encoding_menu = Gtk.Menu(); encoding_item = Gtk.MenuItem(label='Encoding'); encoding_item.set_submenu(encoding_menu)
        for encoding in core.ENCODINGS:
            self.menu_action(encoding_menu, encoding, lambda _item, value=encoding: self.change_encoding(value))
        bar.append(encoding_item)
        eol_menu = Gtk.Menu(); eol_item = Gtk.MenuItem(label='Line endings'); eol_item.set_submenu(eol_menu)
        for label, value in (('Windows (CRLF)', 'CRLF'), ('Unix (LF)', 'LF'), ('Classic Mac (CR)', 'CR')):
            self.menu_action(eol_menu, label, lambda _item, eol=value: self.change_eol(eol))
        bar.append(eol_item)
        view_menu = Gtk.Menu(); view_item = Gtk.MenuItem(label='View'); view_item.set_submenu(view_menu)
        self.menu_action(view_menu, 'Word wrap', self.toggle_wrap)
        self.menu_action(view_menu, 'Dark theme', self.toggle_dark)
        self.menu_action(view_menu, 'Show local folder sidebar', self.toggle_folder, '<Ctrl><Shift>E')
        self.menu_action(view_menu, 'Split view', self.toggle_split)
        self.menu_action(view_menu, 'Open another tab in split view…', self.choose_split)
        self.menu_action(view_menu, 'Next tab', lambda *_: self.switch_tab(1), '<Ctrl>Tab', ('<Ctrl>Page_Down',))
        self.menu_action(view_menu, 'Previous tab', lambda *_: self.switch_tab(-1), '<Ctrl><Shift>Tab', ('<Ctrl>Page_Up', '<Ctrl><Shift>ISO_Left_Tab'))
        self.menu_action(view_menu, 'Show line numbers', lambda *_: self.toggle_setting('lineNumbers'))
        self.menu_action(view_menu, 'Show whitespace', lambda *_: self.toggle_setting('whitespace'))
        self.menu_action(view_menu, 'Highlight current line', lambda *_: self.toggle_setting('activeLine'))
        self.menu_action(view_menu, 'Automatic brackets', lambda *_: self.toggle_setting('autoClose'))
        self.menu_action(view_menu, 'Automatic completion', lambda *_: self.toggle_setting('autocomplete'))
        self.menu_action(view_menu, 'Fold current block', self.fold_current, '<Ctrl><Alt>F')
        self.menu_action(view_menu, 'Unfold all', self.unfold_all)
        self.menu_action(view_menu, 'Zoom in', lambda *_: self.zoom(1), '<Ctrl>plus', ('<Ctrl>equal', '<Ctrl>KP_Add'))
        self.menu_action(view_menu, 'Zoom out', lambda *_: self.zoom(-1), '<Ctrl>minus', ('<Ctrl>underscore', '<Ctrl>KP_Subtract'))
        self.menu_action(view_menu, 'Reset zoom', lambda *_: self.zoom(0), '<Ctrl>0', ('<Ctrl>KP_0',))
        self.menu_action(view_menu, 'Increase tab width', lambda *_: self.change_tab_size(1))
        self.menu_action(view_menu, 'Decrease tab width', lambda *_: self.change_tab_size(-1))
        self.menu_action(view_menu, 'Indent using spaces', lambda *_: self.set_indent_tabs(False))
        self.menu_action(view_menu, 'Indent using tabs', lambda *_: self.set_indent_tabs(True))
        language_menu = Gtk.Menu(); language_item = Gtk.MenuItem(label='Syntax highlighting'); language_item.set_submenu(language_menu)
        for language in ('Auto detect', 'Plain text', 'Python', 'JavaScript', 'JSON', 'HTML', 'CSS', 'C', 'C++', 'Java', 'Shell', 'Markdown', 'XML', 'SQL'):
            self.menu_action(language_menu, language, lambda _item, value=language: self.set_language(value))
        self.menu_action(language_menu, 'Choose from all bundled languages…', self.choose_language)
        view_menu.append(language_item)
        bar.append(view_item)
        tools_menu = Gtk.Menu(); tools_item = Gtk.MenuItem(label='Tools'); tools_item.set_submenu(tools_menu)
        self.menu_action(tools_menu, 'Search this folder…', self.find_in_files, '<Ctrl><Shift>F')
        self.menu_action(tools_menu, 'Record macro', self.toggle_recording, '<Ctrl><Shift>R')
        self.menu_action(tools_menu, 'Play macro', self.play_macro, '<Ctrl><Shift>P')
        self.menu_action(tools_menu, 'Show supported features', self.show_features)
        bar.append(tools_item)
        help_menu = Gtk.Menu(); help_item = Gtk.MenuItem(label='Help'); help_item.set_submenu(help_menu)
        self.menu_action(help_menu, 'Keyboard shortcuts', self.show_shortcuts)
        self.menu_action(help_menu, 'About AnoteP', self.about)
        bar.append(help_item)
        return bar

    def menu_action(self, menu, label, callback, accelerator=None, aliases=()):
        item = Gtk.MenuItem(label=label)
        item.connect('activate', lambda widget: self.dispatch_tool(widget, callback))
        menu.append(item)
        if accelerator:
            item._accelerator = accelerator
            item._accelerators = (accelerator, *aliases)
        return item

    def install_accelerators(self):
        group = Gtk.AccelGroup()
        self.window.add_accel_group(group)
        for child in self.window.get_children():
            self._add_accelerators(child, group)

    def _add_accelerators(self, widget, group):
        if isinstance(widget, Gtk.MenuBar):
            for top in widget.get_children():
                submenu = top.get_submenu()
                if submenu:
                    for item in submenu.get_children():
                        for index, accel in enumerate(getattr(item, '_accelerators', ())):
                            key, mods = Gtk.accelerator_parse(accel)
                            flags = Gtk.AccelFlags.VISIBLE if index == 0 else Gtk.AccelFlags(0)
                            item.add_accelerator('activate', group, key, mods, flags)
        for child in widget.get_children() if hasattr(widget, 'get_children') else ():
            self._add_accelerators(child, group)

    def restore(self):
        state = {}
        try:
            state = core.parse_workspace(core.read_file(self.workspace, core.MAX_SESSION_BYTES).decode('utf-8'))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, UnicodeError):
            self.show_error('The recovery snapshot could not be loaded. Original files were not changed.')
        self.settings.update(state.get('settings', {}) if isinstance(state, dict) else {})
        self.settings['fontSize'] = max(9, min(30, int(self.settings.get('fontSize', 14))))
        if self.settings.get('tabSize') not in (2, 4, 8): self.settings['tabSize'] = 4
        docs = state.get('documents', []) if isinstance(state, dict) else []
        for data in docs[:30] if isinstance(docs, list) else []:
            if isinstance(data, dict) and isinstance(data.get('text', ''), str):
                self.add_document(data, False)
        if not self.documents:
            self.new_document()
        target = state.get('activeId') if isinstance(state, dict) else None
        if target:
            for index, document in enumerate(self.documents):
                if document.id == target:
                    self.notebook.set_current_page(index)
                    break
        self.render_tabs(); self.update_status()

    def add_document(self, data=None, activate=True):
        if len(self.documents) >= 30:
            self.show_error('The workspace is limited to 30 tabs.')
            return None
        document = Document(self, data)
        self.documents.append(document)
        document.host._document = document
        label_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        title = Gtk.Label(label=('● ' if document.dirty() else '') + document.name)
        label_box.pack_start(title, False, False, 0)
        close = Gtk.Button(label='×'); close.set_relief(Gtk.ReliefStyle.NONE)
        close.set_focus_on_click(False); close.set_size_request(22, 22)
        close.connect('clicked', lambda *_args, target=document: self.remove_document(target))
        label_box.pack_start(close, False, False, 0)
        self.notebook.append_page(document.host, label_box)
        self.notebook.set_tab_reorderable(document.host, True)
        self.notebook.set_tab_detachable(document.host, False)
        document.host.show_all(); label_box.show_all()
        if activate:
            self.notebook.set_current_page(len(self.documents) - 1)
            self.active = document
            self.focused_view = document.view
            document.view.grab_focus()
        self.render_tabs()
        self.schedule_recovery()
        return document

    def new_document(self, *_):
        names = {d.name for d in self.documents}
        n = 1
        while 'new ' + str(n) in names:
            n += 1
        return self.add_document({'name': 'new ' + str(n), 'eol': 'CRLF'})

    def switched(self, _notebook, _page, page_num):
        if 0 <= page_num < len(self.documents):
            self.active = self.notebook.get_nth_page(page_num)._document
            self.focused_view = self.active.view
            self.active.view.grab_focus()
            self.update_status(); self.render_tabs()
            self.schedule_recovery()

    def reordered(self, _notebook, child, page_num):
        document = getattr(child, '_document', None)
        if document in self.documents:
            self.documents.remove(document)
            self.documents.insert(max(0, min(page_num, len(self.documents))), document)
            self.render_tabs(); self.schedule_recovery()

    def render_tabs(self):
        for document in self.documents:
            page = document.host
            label_box = self.notebook.get_tab_label(page)
            if not label_box:
                continue
            label = label_box.get_children()[0]
            label.set_text(('● ' if document.dirty() else '') + document.name)
            label.set_tooltip_text(document.name)
        if self.active:
            self.title_label.set_text(self.active.name + (' *' if self.active.dirty() else ''))

    def current(self):
        if self.focused_view is not None:
            buffer = self.focused_view.get_buffer()
            focused = next((document for document in self.documents if document.buffer == buffer), None)
            if focused is not None: return focused
        return self.active

    def update_status(self):
        document = self.current()
        if not document:
            return
        mark = document.buffer.get_insert()
        iterator = document.buffer.get_iter_at_mark(mark)
        line = iterator.get_line() + 1
        column = iterator.get_line_offset() + 1
        language = document.buffer.get_language()
        self.status.set_text('Ln %d  Col %d    Length: %d    %s    %s    %s' %
                             (line, column, document.buffer.get_char_count(), document.encoding, document.eol,
                              language.get_name() if language else 'Plain text'))

    def open_picker(self, *_):
        dialog = Gtk.FileChooserNative.new('Open local documents', self.window,
                                            Gtk.FileChooserAction.OPEN, '_Open', '_Cancel')
        dialog.set_select_multiple(True)
        try:
            if dialog.run() == Gtk.ResponseType.ACCEPT:
                for path in dialog.get_filenames()[:30]:
                    try:
                        self.open_document(Path(path).absolute().as_uri())
                    except (OSError, ValueError) as error:
                        self.show_error(str(error))
        finally:
            dialog.destroy()

    def open_document(self, uri, encoding='', line=0):
        payload = core.opened_document(uri, encoding, line)
        existing = next((d for d in self.documents if d.uri == payload['uri']), None)
        if existing and not encoding:
            self.notebook.set_current_page(self.documents.index(existing))
            self.focused_view = existing.view
            existing.view.grab_focus()
            if line: self.select_line(existing, line)
            return existing
        if existing:
            if existing.dirty():
                self.show_status_message('Save or discard edits before reloading with another encoding.'); return existing
            existing.buffer.set_text(payload['text']); existing.encoding = payload['encoding']; existing.eol = payload['eol']
            existing.fingerprint = payload['fingerprint']; existing.mark_clean()
            self.notebook.set_current_page(self.documents.index(existing)); return existing
        if len(self.documents) == 1 and not self.documents[0].uri and not self.documents[0].text() and not self.documents[0].dirty():
            empty = self.documents.pop(0)
            self.notebook.remove_page(0)
        document = self.add_document(payload)
        if document: self.remember_file(document)
        if document and line: self.select_line(document, line)
        return document

    def choose_save_path(self, name):
        dialog = Gtk.FileChooserNative.new('Save document', self.window,
                                            Gtk.FileChooserAction.SAVE, '_Save', '_Cancel')
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name(name or 'document.txt')
        try:
            return Path(dialog.get_filename()).absolute() if dialog.run() == Gtk.ResponseType.ACCEPT else None
        finally:
            dialog.destroy()

    def save_current(self, save_as=False, force=False, *_, document=None):
        document = document or self.current()
        if not document:
            return False
        picked = save_as or not document.uri
        target = self.choose_save_path(document.name) if picked else core.local_path(document.uri)
        if target is None:
            return False
        if not picked and not force and document.fingerprint:
            try:
                if core.fingerprint(core.read_file(target)) != document.fingerprint:
                    answer = self.confirm('The file changed outside AnoteP. Overwrite it?')
                    if answer != Gtk.ResponseType.YES:
                        return False
            except FileNotFoundError:
                pass
        try:
            data = core.encode(document.text(), document.encoding, document.eol)
            with target.open('wb') as output:
                output.write(data); output.flush(); os.fsync(output.fileno())
        except (OSError, ValueError) as error:
            self.show_error(str(error)); return False
        document.uri = target.as_uri(); document.name = target.name
        self.remember_file(document); self.detect_language(document)
        document.fingerprint = core.fingerprint(data); document.mark_clean()
        self.render_tabs(); self.update_status(); self.schedule_recovery()
        return True

    def save_document(self, document):
        return self.save_current(document=document)

    def select_all(self):
        document = self.current()
        if document:
            document.buffer.select_range(document.buffer.get_start_iter(), document.buffer.get_end_iter())

    def close_current(self, *_):
        document = self.active
        if document:
            self.close_document(document)

    def remove_document(self, document, prompt=True):
        if prompt and document.dirty():
            response = self.confirm('Save changes to %s before closing?' % document.name, Gtk.ButtonsType.NONE)
            if response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT): return False
            if response == Gtk.ResponseType.YES and not self.save_document(document):
                return False
        index = self.documents.index(document)
        self.focused_view = None
        self.documents.remove(document)
        # Close views of this buffer before destroying its tab.
        for owner in self.documents:
            if owner.clone and owner.clone.get_buffer() == document.buffer:
                scroll = owner.clone.get_parent(); owner.host.remove(scroll); scroll.destroy(); owner.clone = None
        self.notebook.remove_page(index)
        if not self.documents:
            self.new_document()
        else:
            self.notebook.set_current_page(min(index, len(self.documents) - 1))
            self.active = self.documents[self.notebook.get_current_page()]
            self.focused_view = self.active.view
        self.render_tabs(); self.schedule_recovery()
        return True

    def close_document(self, document):
        return self.remove_document(document, True)

    def confirm(self, message, buttons=None):
        if buttons is None:
            buttons = Gtk.ButtonsType.YES_NO
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                   message_type=Gtk.MessageType.QUESTION,
                                   buttons=buttons, text='AnoteP')
        dialog.format_secondary_text(message)
        if buttons == Gtk.ButtonsType.NONE:
            dialog.add_button('_Cancel', Gtk.ResponseType.CANCEL)
            dialog.add_button('_Discard', Gtk.ResponseType.NO)
            dialog.add_button('_Save', Gtk.ResponseType.YES)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)
        result = dialog.run(); dialog.destroy(); return result

    def schedule_recovery(self):
        if self.loading:
            return
        if self.recovery_source:
            GLib.source_remove(self.recovery_source)
            self.recovery_source = None
        if self.recovery_started is None: self.recovery_started = time.monotonic()
        elif time.monotonic()-self.recovery_started >= 1:
            self.persist(); return
        self.recovery_source = GLib.timeout_add(500, self.persist)

    def persist(self):
        if self.recovery_source: GLib.source_remove(self.recovery_source)
        self.recovery_source = None
        self.recovery_started = None
        state = {'version': 1, 'activeId': self.active.id if self.active else '',
                 'settings': self.settings, 'documents': []}
        for document in self.documents:
            state['documents'].append({'id': document.id, 'name': document.name, 'uri': document.uri,
                                       'text': document.text(), 'encoding': document.encoding, 'eol': document.eol,
                                       'dirty': document.dirty(), 'fingerprint': document.fingerprint,
                                       'language': document.language, 'bookmarks': self.bookmark_lines(document),
                                       'cursor': {'line': document.buffer.get_iter_at_mark(document.buffer.get_insert()).get_line(),
                                                  'ch': document.buffer.get_iter_at_mark(document.buffer.get_insert()).get_line_offset()}})
        try:
            core.save_workspace(self.workspace, json.dumps(state, ensure_ascii=False))
        except (OSError, ValueError) as error:
            self.show_error('Recovery could not be saved: ' + str(error))
        return False

    def toggle_wrap(self, *_):
        enabled = not self.settings.get('wrap', False)
        self.settings['wrap'] = enabled
        self.apply_settings()

    def toggle_dark(self, *_):
        self.settings['dark'] = not self.settings.get('dark', False)
        self.apply_settings()

    def about(self, *_):
        dialog = Gtk.AboutDialog(transient_for=self.window, modal=True)
        dialog.set_program_name('AnoteP'); dialog.set_version(VERSION)
        dialog.set_comments('Offline native Linux text editor')
        dialog.set_license('MIT'); dialog.run(); dialog.destroy()

    def show_error(self, message):
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                   message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text='AnoteP')
        dialog.format_secondary_text(str(message)); dialog.run(); dialog.destroy()

    def close(self, *_):
        if self.closing:
            return True
        self.closing = True
        for document in list(self.documents):
            if document.dirty():
                result = self.confirm('Save changes to %s before closing?' % document.name,
                                      Gtk.ButtonsType.NONE)
                if result in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT):
                    self.closing = False; return True
                if result == Gtk.ResponseType.YES and not self.save_document(document):
                    self.closing = False; return True
        self.persist()
        self.window.destroy()
        return True


def arguments(argv=None):
    parser = argparse.ArgumentParser(description='AnoteP offline native Linux text editor.')
    parser.add_argument('--version', action='version', version='AnoteP ' + VERSION)
    parser.add_argument('--assets', type=Path, default=HERE / 'assets')
    parser.add_argument('--profile', type=Path, default=Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'AnoteP')
    parser.add_argument('files', nargs='*')
    return parser.parse_args(argv)


def create_application(args):
    # Each profile owns one window. GApplication forwards later launches and
    # resolves file arguments in the launching process's working directory.
    profile_id = hashlib.sha256(os.fsencode(args.profile.resolve())).hexdigest()[:32]
    application = Gtk.Application(application_id='io.github.bash_vibecoder.AnoteP.p' + profile_id,
                                  flags=Gio.ApplicationFlags.HANDLES_OPEN)
    application.editor = None

    def ensure_editor():
        if application.editor is None:
            application.editor = Editor(args.assets, args.profile)
            application.add_window(application.editor.window)
            application.editor.window.show_all()
        return application.editor

    def activate(_application):
        editor = ensure_editor()
        editor.window.present_with_time(Gtk.get_current_event_time())
        if editor.active:
            editor.active.view.grab_focus()

    def open_files(_application, files, _count, _hint):
        editor = ensure_editor()
        for file in files[:30]:
            try:
                editor.open_document(file.get_uri())
            except (OSError, ValueError) as error:
                editor.show_error(str(error))
        activate(application)

    def startup(_application):
        def close():
            if application.editor:
                application.editor.close()
            return False
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, close)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, close)

    application.connect('startup', startup)
    application.connect('activate', activate)
    application.connect('open', open_files)
    return application


def main():
    args = arguments()
    load_gui()
    if not Gtk.init_check()[0]:
        raise SystemExit('AnoteP needs a graphical Linux desktop (DISPLAY or Wayland).')
    application = create_application(args)
    return application.run([sys.argv[0], '--', *args.files])


if __name__ == '__main__':
    sys.exit(main())
