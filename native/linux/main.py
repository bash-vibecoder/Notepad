#!/usr/bin/python3
"""Small native GTK host for AnoteP's offline Linux editor.

The Linux build deliberately uses Gtk.TextView instead of an embedded browser.
That keeps the application local and removes the WebKitGTK runtime entirely.
The editor keeps document data in the process, uses core.py for file fidelity,
and writes the same recovery JSON shape as the other AnoteP hosts.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time

import core

from version import VERSION

HERE = Path(__file__).resolve().parent


def load_gui():
    """Load only the GTK bindings used by the native editor."""
    global GLib, Gtk
    try:
        import gi
        gi.require_version('Gtk', '3.0')
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError) as error:
        raise SystemExit('AnoteP needs GTK 3 and PyGObject to start. ' + str(error)) from None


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
        self.buffer = Gtk.TextBuffer()
        self.buffer.set_text(core.normalize(str(data.get('text') or '')))
        self.buffer.set_modified(self.initial_dirty)
        self.buffer.connect('modified-changed', self.changed)
        self.buffer.connect('changed', self.changed)
        self.view = Gtk.TextView(buffer=self.buffer)
        self.view.set_monospace(True)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if editor.settings.get('wrap') else Gtk.WrapMode.NONE)
        self.view.set_left_margin(8)
        self.view.set_right_margin(8)
        self.view.set_top_margin(6)
        self.view.set_bottom_margin(20)
        self.view.set_accepts_tab(True)
        self.view.connect('move-cursor', self.cursor_changed)
        self.view.connect('button-release-event', self.cursor_changed)
        self.view.connect('key-release-event', self.cursor_changed)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroller.add(self.view)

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
        return self.initial_dirty or self.buffer.get_modified()

    def text(self):
        return _text(self.buffer)

    def mark_clean(self):
        self.initial_dirty = False
        self.buffer.set_modified(False)


class Editor:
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
        self.settings = {'dark': False, 'fontSize': 14, 'tabSize': 4,
                         'indentWithTabs': True, 'wrap': False,
                         'lineNumbers': True, 'folderUri': '', 'folderName': ''}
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
        root.pack_start(self.menu(), False, False, 0)
        toolbar = Gtk.Toolbar()
        toolbar.set_icon_size(Gtk.IconSize.SMALL_TOOLBAR)
        for label, icon, callback in (('New', 'document-new', self.new_document),
                                       ('Open', 'document-open', self.open_picker),
                                       ('Save', 'document-save', lambda *_: self.save_current()),
                                       ('Save As', 'document-save-as', lambda *_: self.save_current(True))):
            button = Gtk.ToolButton.new_from_stock(icon)
            button.set_label(label)
            button.set_tooltip_text(label)
            button.connect('clicked', callback)
            toolbar.insert(button, -1)
        root.pack_start(toolbar, False, False, 0)
        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        self.notebook.set_tab_pos(Gtk.PositionType.TOP)
        self.notebook.connect('switch-page', self.switched)
        root.pack_start(self.notebook, True, True, 0)
        self.status = Gtk.Label()
        self.status.set_xalign(0)
        self.status.set_margin_start(8); self.status.set_margin_end(8); self.status.set_margin_top(4); self.status.set_margin_bottom(4)
        root.pack_start(self.status, False, False, 0)
        self.install_accelerators()

    def menu(self):
        bar = Gtk.MenuBar()
        file_menu = Gtk.Menu(); file_item = Gtk.MenuItem(label='File'); file_item.set_submenu(file_menu)
        self.menu_action(file_menu, 'New', self.new_document, '<Ctrl>N')
        self.menu_action(file_menu, 'Open…', self.open_picker, '<Ctrl>O')
        self.menu_action(file_menu, 'Save', lambda *_: self.save_current(), '<Ctrl>S')
        self.menu_action(file_menu, 'Save As…', lambda *_: self.save_current(True), '<Ctrl><Shift>S')
        self.menu_action(file_menu, 'Close', self.close_current, '<Ctrl>W')
        file_menu.append(Gtk.SeparatorMenuItem())
        self.menu_action(file_menu, 'Quit', lambda *_: self.close(), '<Ctrl>Q')
        bar.append(file_item)
        edit_menu = Gtk.Menu(); edit_item = Gtk.MenuItem(label='Edit'); edit_item.set_submenu(edit_menu)
        self.menu_action(edit_menu, 'Cut', lambda *_: self.active and self.active.view.emit('cut-clipboard'), '<Ctrl>X')
        self.menu_action(edit_menu, 'Copy', lambda *_: self.active and self.active.view.emit('copy-clipboard'), '<Ctrl>C')
        self.menu_action(edit_menu, 'Paste', lambda *_: self.active and self.active.view.emit('paste-clipboard'), '<Ctrl>V')
        self.menu_action(edit_menu, 'Select All', lambda *_: self.select_all(), '<Ctrl>A')
        bar.append(edit_item)
        view_menu = Gtk.Menu(); view_item = Gtk.MenuItem(label='View'); view_item.set_submenu(view_menu)
        self.menu_action(view_menu, 'Word wrap', self.toggle_wrap)
        self.menu_action(view_menu, 'Dark theme', self.toggle_dark)
        bar.append(view_item)
        help_menu = Gtk.Menu(); help_item = Gtk.MenuItem(label='Help'); help_item.set_submenu(help_menu)
        self.menu_action(help_menu, 'About AnoteP', self.about)
        bar.append(help_item)
        return bar

    def menu_action(self, menu, label, callback, accelerator=None):
        item = Gtk.MenuItem(label=label)
        item.connect('activate', callback)
        menu.append(item)
        if accelerator:
            item._accelerator = accelerator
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
                        accel = getattr(item, '_accelerator', None)
                        if accel:
                            key, mods = Gtk.accelerator_parse(accel)
                            item.add_accelerator('activate', group, key, mods, Gtk.AccelFlags.VISIBLE)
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
        label = Gtk.Label()
        self.notebook.append_page(document.scroller, label)
        self.notebook.set_tab_reorderable(document.scroller, False)
        self.notebook.set_tab_detachable(document.scroller, False)
        if activate:
            self.notebook.set_current_page(len(self.documents) - 1)
        self.render_tabs()
        return document

    def new_document(self, *_):
        names = {d.name for d in self.documents}
        n = 1
        while 'new ' + str(n) in names:
            n += 1
        return self.add_document({'name': 'new ' + str(n), 'eol': 'CRLF'})

    def switched(self, _notebook, _page, page_num):
        if 0 <= page_num < len(self.documents):
            self.active = self.documents[page_num]
            self.update_status(); self.render_tabs()

    def render_tabs(self):
        for index, document in enumerate(self.documents):
            page = self.notebook.get_nth_page(index)
            label = Gtk.Label(label=('● ' if document.dirty() else '') + document.name)
            label.set_tooltip_text(document.name)
            self.notebook.set_tab_label(page, label)
        if self.active:
            self.title_label.set_text(self.active.name + (' *' if self.active.dirty() else ''))

    def current(self):
        return self.active

    def update_status(self):
        document = self.current()
        if not document:
            return
        mark = document.buffer.get_insert()
        iterator = document.buffer.get_iter_at_mark(mark)
        line = iterator.get_line() + 1
        column = iterator.get_line_offset() + 1
        self.status.set_text('Ln %d  Col %d    Length: %d    %s    %s' %
                             (line, column, len(document.text()), document.encoding, document.eol))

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
            self.notebook.set_current_page(self.documents.index(existing)); return existing
        if existing:
            existing.buffer.set_text(payload['text']); existing.encoding = payload['encoding']; existing.eol = payload['eol']
            existing.fingerprint = payload['fingerprint']; existing.mark_clean()
            self.notebook.set_current_page(self.documents.index(existing)); return existing
        if len(self.documents) == 1 and not self.documents[0].uri and not self.documents[0].text() and not self.documents[0].dirty():
            empty = self.documents.pop(0)
            self.notebook.remove_page(0)
        return self.add_document(payload)

    def choose_save_path(self, name):
        dialog = Gtk.FileChooserNative.new('Save document', self.window,
                                            Gtk.FileChooserAction.SAVE, '_Save', '_Cancel')
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name(name or 'document.txt')
        try:
            return Path(dialog.get_filename()).absolute() if dialog.run() == Gtk.ResponseType.ACCEPT else None
        finally:
            dialog.destroy()

    def save_current(self, save_as=False, force=False, *_):
        document = self.current()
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
        data = core.encode(document.text(), document.encoding, document.eol)
        with target.open('wb') as output:
            output.write(data); output.flush(); os.fsync(output.fileno())
        document.uri = target.as_uri(); document.name = target.name
        document.fingerprint = core.fingerprint(data); document.mark_clean()
        self.render_tabs(); self.update_status(); self.schedule_recovery()
        return True

    def save_document(self, document):
        if document is not self.active:
            old = self.active; self.active = document; result = self.save_current(); self.active = old; return result
        return self.save_current()

    def select_all(self):
        document = self.current()
        if document:
            document.buffer.select_range(document.buffer.get_start_iter(), document.buffer.get_end_iter())

    def close_current(self, *_):
        document = self.current()
        if document:
            self.close_document(document)

    def remove_document(self, document, prompt=True):
        if prompt and document.dirty():
            response = self.confirm('Save changes to %s before closing?' % document.name, Gtk.ButtonsType.YES_NO)
            if response == Gtk.ResponseType.YES and not self.save_document(document):
                return False
        index = self.documents.index(document)
        self.notebook.remove_page(index)
        self.documents.remove(document)
        if not self.documents:
            self.new_document()
        else:
            self.notebook.set_current_page(min(index, len(self.documents) - 1))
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
        result = dialog.run(); dialog.destroy(); return result

    def schedule_recovery(self):
        if self.loading:
            return
        if self.recovery_source:
            GLib.source_remove(self.recovery_source)
        self.recovery_source = GLib.timeout_add(500, self.persist)

    def persist(self):
        self.recovery_source = None
        state = {'version': 1, 'activeId': self.active.id if self.active else '',
                 'settings': self.settings, 'documents': []}
        for document in self.documents:
            state['documents'].append({'id': document.id, 'name': document.name, 'uri': document.uri,
                                       'text': document.text(), 'encoding': document.encoding, 'eol': document.eol,
                                       'dirty': document.dirty(), 'fingerprint': document.fingerprint})
        try:
            core.save_workspace(self.workspace, json.dumps(state, ensure_ascii=False))
        except (OSError, ValueError) as error:
            self.show_error('Recovery could not be saved: ' + str(error))
        return False

    def toggle_wrap(self, *_):
        enabled = not self.settings.get('wrap', False)
        self.settings['wrap'] = enabled
        for document in self.documents:
            document.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if enabled else Gtk.WrapMode.NONE)
        self.schedule_recovery()

    def toggle_dark(self, *_):
        self.settings['dark'] = not self.settings.get('dark', False)
        Gtk.Settings.get_default().set_property('gtk-application-prefer-dark-theme', self.settings['dark'])
        self.schedule_recovery()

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
                                      Gtk.ButtonsType.YES_NO)
                if result == Gtk.ResponseType.YES and not self.save_document(document):
                    self.closing = False; return True
        self.persist()
        Gtk.main_quit()
        return True


def arguments():
    parser = argparse.ArgumentParser(description='AnoteP offline native Linux text editor.')
    parser.add_argument('--version', action='version', version='AnoteP ' + VERSION)
    parser.add_argument('--assets', type=Path, default=HERE / 'assets')
    parser.add_argument('--profile', type=Path, default=Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'AnoteP')
    parser.add_argument('files', nargs='*')
    return parser.parse_args()


def main():
    args = arguments()
    load_gui()
    if not Gtk.init_check()[0]:
        raise SystemExit('AnoteP needs a graphical Linux desktop (DISPLAY or Wayland).')
    editor = Editor(args.assets, args.profile, args.files)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: (editor.close(), False)[1])
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: (editor.close(), False)[1])
    editor.window.show_all()
    Gtk.main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
