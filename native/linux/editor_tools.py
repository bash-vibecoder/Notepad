"""Native editor commands shared by menus, toolbar and keyboard shortcuts."""
from pathlib import Path
import re
import threading

import core
import gui


def bind_gui():
    global Gdk, GLib, Gtk, GtkSource, Pango
    Gdk, GLib, Gtk, GtkSource, Pango = gui.Gdk, gui.GLib, gui.Gtk, gui.GtkSource, gui.Pango


class EditorTools:
    def build_toolbar(self):
        # FlowBox wraps complete buttons instead of clipping icons or hiding actions.
        box = Gtk.FlowBox()
        box.set_selection_mode(Gtk.SelectionMode.NONE)
        box.set_max_children_per_line(24)
        box.set_min_children_per_line(1)
        box.set_column_spacing(2)
        box.set_row_spacing(2)
        self.tool_buttons = {}
        actions = [
            ('new', 'New', self.new_document), ('open', 'Open', self.open_picker),
            ('save', 'Save', lambda *_: self.save_current()), ('saveAll', 'Save all', self.save_all),
            ('cut', 'Cut', lambda *_: self.clipboard('cut-clipboard')),
            ('copy', 'Copy', lambda *_: self.clipboard('copy-clipboard')),
            ('paste', 'Paste', lambda *_: self.clipboard('paste-clipboard')),
            ('undo', 'Undo', self.undo), ('redo', 'Redo', self.redo),
            ('find', 'Find', self.show_search), ('replace', 'Replace', lambda *_: self.show_search(replace=True)),
            ('wrap', 'Wrap', self.toggle_wrap), ('whitespace', 'Spaces', lambda *_: self.toggle_setting('whitespace')),
            ('bookmark', 'Bookmark', self.toggle_bookmark), ('split', 'Split', self.toggle_split),
            ('recordMacro', 'Record', self.toggle_recording), ('playMacro', 'Play', self.play_macro),
        ]
        for name, label, callback in actions:
            button = Gtk.Button()
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.set_focus_on_click(False)
            button.set_tooltip_text(label)
            row = Gtk.Box(spacing=4)
            icon = Gtk.Image.new_from_file(str(Path(__file__).parent / 'assets/toolbar' / (name + '.svg')))
            row.pack_start(icon, False, False, 0)
            row.pack_start(Gtk.Label(label=label), False, False, 0)
            button.add(row)
            button.connect('clicked', self.dispatch_tool, callback)
            self.tool_buttons[name] = button
            box.add(button)
        return box

    def dispatch_tool(self, _widget, callback):
        try:
            return callback(_widget)
        except (OSError, ValueError) as error:
            self.show_error(str(error))

    def focus_document(self, document, view):
        self.focused_view = view
        self.update_status()
        return False

    def apply_document_settings(self, document):
        for view in (document.view, document.clone):
            if view is not None:
                self.apply_view_settings(view, document)
        for view in getattr(document, 'extra_views', []): self.apply_view_settings(view, document)
        document.completion.set_property('activation', GtkSource.CompletionActivation.USER_REQUESTED |
                                         (GtkSource.CompletionActivation.INTERACTIVE if self.settings.get('autocomplete') else GtkSource.CompletionActivation(0)))
        scheme = GtkSource.StyleSchemeManager.get_default().get_scheme('oblivion' if self.settings.get('dark') else 'kate')
        document.buffer.set_style_scheme(scheme)

    def apply_view_settings(self, view, document):
        settings = self.settings
        view.set_show_line_numbers(bool(settings.get('lineNumbers', True)))
        view.set_show_line_marks(True)
        view.set_highlight_current_line(bool(settings.get('activeLine', True)))
        view.set_auto_indent(True)
        view.set_indent_on_tab(True)
        view.set_smart_backspace(True)
        view.set_tab_width(settings['tabSize'])
        view.set_insert_spaces_instead_of_tabs(not settings.get('indentWithTabs', True))
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if settings.get('wrap') else Gtk.WrapMode.NONE)
        view.set_monospace(True)
        view.override_font(Pango.FontDescription('Monospace ' + str(settings['fontSize'])))
        view.get_space_drawer().set_types_for_locations(GtkSource.SpaceLocationFlags.ALL, GtkSource.SpaceTypeFlags.ALL)
        view.get_space_drawer().set_enable_matrix(bool(settings.get('whitespace')))
        marks = GtkSource.MarkAttributes()
        marks.set_icon_name('bookmark-new-symbolic')
        color = Gdk.RGBA(); color.parse('#435779' if settings.get('dark') else '#e4edf9')
        marks.set_background(color)
        view.set_mark_attributes('bookmark', marks, 10)

    def apply_settings(self):
        self.settings['fontSize'] = max(9, min(30, int(self.settings.get('fontSize', 14))))
        if self.settings.get('tabSize') not in (2, 4, 8):
            self.settings['tabSize'] = 4
        Gtk.Settings.get_default().set_property('gtk-application-prefer-dark-theme', bool(self.settings.get('dark')))
        for document in self.documents:
            self.apply_document_settings(document)
        for name, label in [('searchRegex', 'Regex'), ('searchCase', 'Match case'), ('searchWord', 'Whole word')]:
            for button in self.search_options.get_children():
                if button.get_label() == label: button.set_active(bool(self.settings.get(name)))
        self.schedule_recovery()

    def toggle_setting(self, setting):
        self.settings[setting] = not self.settings.get(setting, False)
        self.apply_settings()

    def detect_language(self, document):
        manager = GtkSource.LanguageManager.get_default()
        language = manager.get_language(document.language) if document.language else manager.guess_language(document.name, None)
        if language and language.get_id() == 'python' and not document.language:
            language = manager.get_language('python3')
        if not language and not document.language:
            text = document.buffer.get_text(document.buffer.get_start_iter(), document.buffer.get_iter_at_offset(min(document.buffer.get_char_count(), 4096)), True)
            guesses = [(r'^#!.*python|\bdef \w+\(.*\):|\bfrom \w+ import\b', 'python3'),
                       (r'^#!.*(?:bash|/sh)|^\s*(?:export \w+=|if \[)', 'sh'),
                       (r'\b(?:const|let) \w+\s*=|\bfunction \w+\(', 'js'),
                       (r'^\s*[{\[]\s*"', 'json'), (r'^\s*(?:<!DOCTYPE html|<html)', 'html'),
                       (r'^\s*<\?xml', 'xml'), (r'^\s*#include\b', 'cpp')]
            language = next((manager.get_language(name) for pattern, name in guesses if re.search(pattern, text, re.MULTILINE)), None)
        if document.buffer.get_language() != language:
            document.buffer.set_language(language)

    def set_language(self, value):
        document = self.current()
        if not document:
            return
        document.language = {'Auto detect':'', 'Plain text':'plain', 'Python':'python3', 'JavaScript':'js',
                             'Shell':'sh', 'C++':'cpp', 'Markdown':'markdown'}.get(value, value.lower())
        self.detect_language(document)
        self.update_status(); self.schedule_recovery()

    def choose_language(self, *_):
        manager = GtkSource.LanguageManager.get_default()
        languages = sorted((manager.get_language(value) for value in manager.get_language_ids()), key=lambda language: language.get_name())
        dialog = Gtk.Dialog(title='Choose syntax language', transient_for=self.window, modal=True)
        dialog.add_button('_Cancel', Gtk.ResponseType.CANCEL); dialog.add_button('_Apply', Gtk.ResponseType.OK)
        combo = Gtk.ComboBoxText()
        combo.append('', 'Auto detect'); combo.append('plain', 'Plain text')
        for language in languages:
            if not language.get_hidden(): combo.append(language.get_id(), language.get_name())
        combo.set_active_id(self.current().language)
        dialog.get_content_area().pack_start(combo, False, False, 12)
        dialog.show_all(); response = dialog.run(); value = combo.get_active_id(); dialog.destroy()
        if response == Gtk.ResponseType.OK and value is not None:
            document = self.current(); document.language = value
            self.detect_language(document); self.update_status(); self.schedule_recovery()

    def clipboard(self, action):
        view = self.focused_view or (self.active.view if self.active else None)
        if view:
            view.emit(action)

    def undo(self, *_):
        document = self.current()
        if document and document.buffer.can_undo():
            document.buffer.undo()

    def redo(self, *_):
        document = self.current()
        if document and document.buffer.can_redo():
            document.buffer.redo()

    def line_bounds(self, document=None):
        document = document or self.current()
        buffer = document.buffer
        selection = buffer.get_selection_bounds()
        start, end = selection if selection else (buffer.get_iter_at_mark(buffer.get_insert()), buffer.get_iter_at_mark(buffer.get_insert()))
        start, end = start.copy(), end.copy()
        start.set_line_offset(0)
        if selection and end.starts_line() and end.compare(start) > 0:
            end.backward_char()
        if not end.ends_line():
            end.forward_to_line_end()
        return start, end

    def replace_range(self, document, start, end, value):
        buffer = document.buffer
        offset = start.get_offset()
        buffer.begin_user_action()
        try:
            buffer.delete(start, end)
            buffer.insert(buffer.get_iter_at_offset(offset), value)
        finally:
            buffer.end_user_action()

    def transform_text(self, transform):
        document = self.current()
        if document:
            start, end = document.buffer.get_selection_bounds() or self.line_bounds(document)
            self.replace_range(document, start, end, transform(document.buffer.get_text(start, end, True)))

    def duplicate_line(self, *_):
        document = self.current()
        if not document:
            return
        buffer = document.buffer
        selection = buffer.get_selection_bounds()
        start, end = selection or self.line_bounds(document)
        value = buffer.get_text(start, end, True)
        buffer.begin_user_action()
        buffer.insert(end, value if selection else '\n' + value)
        buffer.end_user_action()

    def join_lines(self, *_):
        document = self.current()
        if not document:
            return
        start, end = self.line_bounds(document)
        if start.get_line() == end.get_line() and end.get_line() < document.buffer.get_line_count()-1:
            end.forward_line(); end.forward_to_line_end()
        document.buffer.join_lines(start, end)

    def delete_lines(self, *_):
        document = self.current()
        start, end = self.line_bounds(document)
        if not end.is_end():
            end.forward_char()
        elif start.get_offset() > 0:
            start.backward_char()
        self.replace_range(document, start, end, '')

    def move_lines(self, direction):
        document = self.current(); buffer = document.buffer
        start, end = self.line_bounds(document)
        first, last = start.get_line(), end.get_line()
        if direction < 0 and first == 0 or direction > 0 and last == buffer.get_line_count()-1:
            return
        text = buffer.get_text(start, end, True)
        other_start = buffer.get_iter_at_line(first-1 if direction < 0 else last+1)
        other_end = other_start.copy(); other_end.forward_to_line_end()
        adjacent = buffer.get_text(other_start, other_end, True)
        self.replace_range(document, other_start if direction < 0 else start, end if direction < 0 else other_end,
                           text+'\n'+adjacent if direction < 0 else adjacent+'\n'+text)
        buffer.place_cursor(buffer.get_iter_at_line(first+direction))

    def indent_lines(self, backwards=False):
        document = self.current(); start, end = self.line_bounds(document)
        view = self.focused_view or document.view
        (view.unindent_lines if backwards else view.indent_lines)(start, end)

    def toggle_comment(self, *_):
        document = self.current(); start, end = self.line_bounds(document)
        language = document.buffer.get_language()
        prefix = language.get_metadata('line-comment-start') if language else None
        prefix = prefix or '#'
        text = document.buffer.get_text(start, end, True)
        lines = text.split('\n')
        remove = all(not line.strip() or line.lstrip().startswith(prefix) for line in lines)
        result = []
        for line in lines:
            if not line.strip():
                result.append(line); continue
            indent = len(line)-len(line.lstrip())
            body = line[indent:]
            if remove:
                body = body[len(prefix):]
                if body.startswith(' '): body = body[1:]
            else:
                body = prefix+' '+body
            result.append(line[:indent]+body)
        self.replace_range(document, start, end, '\n'.join(result))

    def sort_lines(self, *_, reverse=False):
        document = self.current(); start, end = self.line_bounds(document)
        document.buffer.sort_lines(start, end, GtkSource.SortFlags.REVERSE_ORDER if reverse else GtkSource.SortFlags(0), 0)

    def unique_lines(self, *_):
        document = self.current(); start, end = self.line_bounds(document)
        value = document.buffer.get_text(start, end, True)
        self.replace_range(document, start, end, '\n'.join(dict.fromkeys(value.split('\n'))))

    def trim_lines(self, *_):
        document = self.current(); start, end = document.buffer.get_bounds()
        self.replace_range(document, start, end, re.sub(r'[ \t]+(?=\n|$)', '', document.text()))

    def tabs_to_spaces(self, *_):
        self.transform_text(lambda value: value.expandtabs(self.settings['tabSize']))

    def complete(self, *_):
        view = self.focused_view or self.current().view
        view.emit('show-completion')

    def change_encoding(self, encoding):
        document = self.current()
        if document:
            document.encoding = encoding
            self.render_tabs(); self.update_status(); self.schedule_recovery()

    def change_eol(self, eol):
        document = self.current()
        if document:
            document.eol = eol
            self.render_tabs(); self.update_status(); self.schedule_recovery()

    def set_search_option(self, setting, value):
        self.settings[setting] = value
        self.schedule_recovery()

    def show_search(self, *_args, replace=False):
        self.search_bar.set_no_show_all(False)
        self.search_bar.show_all()
        self.search_bar.set_no_show_all(True)
        self.replace_row.set_visible(replace)
        if not replace:
            self.replace_row.hide()
        selection = self.current().buffer.get_selection_bounds() if self.current() else ()
        if selection:
            selected = self.current().buffer.get_text(*selection, True)
            if '\n' not in selected and len(selected) < 1024:
                self.search_entry.set_text(selected)
        self.search_entry.grab_focus()

    def search_pattern(self):
        query = self.search_entry.get_text()
        if not query:
            return None
        pattern = query if self.settings.get('searchRegex') else re.escape(query)
        if self.settings.get('searchWord'):
            pattern = r'\b(?:'+pattern+r')\b'
        return re.compile(pattern, re.MULTILINE | (0 if self.settings.get('searchCase') else re.IGNORECASE))

    def find_next(self, backwards=False):
        document = self.current()
        try:
            pattern = self.search_pattern()
        except re.error as error:
            self.show_status_message('Invalid regular expression: '+str(error)); return False
        if not document or not pattern:
            return False
        buffer = document.buffer
        selection = buffer.get_selection_bounds()
        offset = selection[0 if backwards else 1].get_offset() if selection else buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
        text = document.text()
        if backwards:
            match = None
            for candidate in pattern.finditer(text, 0, offset): match = candidate
            if match is None:
                for candidate in pattern.finditer(text): match = candidate
        else:
            match = pattern.search(text, offset) or pattern.search(text)
        if match is None:
            self.show_status_message('No matches found.'); return False
        start = buffer.get_iter_at_offset(match.start()); end = buffer.get_iter_at_offset(match.end())
        buffer.select_range(end, start)
        (self.focused_view or document.view).scroll_to_iter(start, .15, False, 0, 0)
        self.show_status_message('Match at line '+str(start.get_line()+1))
        return True

    def replacement(self, match):
        value = self.replace_entry.get_text()
        if not self.settings.get('searchRegex'):
            return value
        # Accept the same $1 capture syntax used by the shared editor.
        value = re.sub(r'\$(\d+)', lambda m: r'\g<'+m[1]+'>' if int(m[1]) <= match.re.groups else '', value)
        return match.expand(value)

    def replace_one(self, *_):
        document = self.current()
        try:
            pattern = self.search_pattern()
            if not document or not pattern: return
            bounds = document.buffer.get_selection_bounds()
            if not bounds or not pattern.fullmatch(document.buffer.get_text(*bounds, True)):
                self.find_next(); return
            match = pattern.fullmatch(document.buffer.get_text(*bounds, True))
            self.replace_range(document, *bounds, self.replacement(match))
            self.find_next()
        except (re.error, IndexError) as error:
            self.show_status_message('Invalid replacement: '+str(error))

    def replace_all(self, *_):
        document = self.current()
        try:
            pattern = self.search_pattern()
            if not document or not pattern: return 0
            text, count = pattern.subn(self.replacement, document.text())
            if count:
                self.replace_range(document, *document.buffer.get_bounds(), text)
            self.show_status_message('Replaced %d matches.' % count)
            return count
        except (re.error, IndexError) as error:
            self.show_status_message('Invalid regular expression or replacement: '+str(error)); return 0

    def goto_line(self, *_):
        document = self.current()
        value = self.prompt_text('Go to line', 'Line number (1–%d)' % document.buffer.get_line_count(), '1')
        if value is not None:
            try: self.select_line(document, int(value))
            except ValueError: self.show_status_message('Enter a line number.')

    def select_line(self, document, line):
        iterator = document.buffer.get_iter_at_line(max(0, min(document.buffer.get_line_count()-1, line-1)))
        document.buffer.place_cursor(iterator)
        (self.focused_view or document.view).scroll_to_iter(iterator, .15, True, 0, .3)

    def bookmark_lines(self, document):
        buffer = document.buffer
        return [line for line in range(buffer.get_line_count()) if buffer.get_source_marks_at_line(line, 'bookmark')]

    def toggle_bookmark(self, *_):
        document = self.current(); buffer = document.buffer
        iterator = buffer.get_iter_at_mark(buffer.get_insert()); line = iterator.get_line()
        marks = buffer.get_source_marks_at_line(line, 'bookmark')
        if marks:
            for mark in marks: buffer.delete_mark(mark)
        else:
            buffer.create_source_mark(None, 'bookmark', buffer.get_iter_at_line(line))
        self.schedule_recovery()

    def jump_bookmark(self, backwards=False):
        document = self.current(); lines = self.bookmark_lines(document)
        if not lines: return
        current = document.buffer.get_iter_at_mark(document.buffer.get_insert()).get_line()
        candidates = [line for line in lines if line < current] if backwards else [line for line in lines if line > current]
        self.select_line(document, ((candidates[-1] if backwards else candidates[0]) if candidates else (lines[-1] if backwards else lines[0]))+1)

    def toggle_split(self, *_):
        document = self.active
        if document.clone:
            scroll = document.clone.get_parent()
            document.host.remove(scroll)
            scroll.destroy(); document.clone = None
            self.focused_view = document.view
        else:
            self.open_split(document)

    def open_split(self, document):
        owner = self.active
        if owner.clone:
            self.toggle_split()
        clone = GtkSource.View.new_with_buffer(document.buffer)
        clone.connect('focus-in-event', lambda *_: self.focus_document(document, clone))
        clone.connect('key-press-event', self.editor_keypress, document)
        clone.get_completion().add_provider(document.completion)
        document.extra_views = getattr(document, 'extra_views', [])+[clone]
        scroll = Gtk.ScrolledWindow(); scroll.add(clone)
        owner.clone = clone; owner.host.pack2(scroll, True, False)
        owner.split_document = document
        # Temporarily configure the second view using its document's preferences.
        self.apply_view_settings(clone, document)
        owner.host.show_all()
        owner.host.set_position(max(200, owner.host.get_allocated_width()//2))

    def choose_split(self, *_):
        dialog = Gtk.Dialog(title='Open in second view', transient_for=self.window, modal=True)
        dialog.add_button('_Cancel', Gtk.ResponseType.CANCEL)
        for index, document in enumerate(self.documents): dialog.add_button(document.name, index+1)
        dialog.show_all(); response = dialog.run(); dialog.destroy()
        if 1 <= response <= len(self.documents): self.open_split(self.documents[response-1])

    def fold_current(self, *_):
        document = self.current(); buffer = document.buffer
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        start = cursor.copy(); start.forward_to_line_end()
        if start.is_end(): return
        text = document.text(); lines = text.split('\n'); line = cursor.get_line()
        indent = len(lines[line])-len(lines[line].lstrip())
        end_line = line+1
        if '{' in lines[line]:
            depth = lines[line].count('{')-lines[line].count('}')
            while end_line < len(lines) and depth > 0:
                depth += lines[end_line].count('{')-lines[end_line].count('}')
                if depth <= 0: break
                end_line += 1
        else:
            while end_line < len(lines) and (not lines[end_line].strip() or len(lines[end_line])-len(lines[end_line].lstrip()) > indent): end_line += 1
        if end_line <= line+1: return
        end = buffer.get_iter_at_line(min(end_line, buffer.get_line_count()-1))
        if end.get_offset() <= start.get_offset(): return
        if document.folds:
            for first, last in list(document.folds):
                if buffer.get_iter_at_mark(first).get_line() == line:
                    buffer.remove_tag(document.fold_tag, buffer.get_iter_at_mark(first), buffer.get_iter_at_mark(last))
                    buffer.delete_mark(first); buffer.delete_mark(last); document.folds.remove((first,last)); return
        buffer.apply_tag(document.fold_tag, start, end)
        document.folds.append((buffer.create_mark(None, start, True), buffer.create_mark(None, end, False)))

    def unfold_all(self, *_):
        document = self.current()
        document.buffer.remove_tag(document.fold_tag, *document.buffer.get_bounds())
        for start, end in document.folds: document.buffer.delete_mark(start); document.buffer.delete_mark(end)
        document.folds.clear()

    def show_status_message(self, message):
        self.status.set_text(message)

    def zoom(self, direction):
        self.settings['fontSize'] = 14 if direction == 0 else max(9, min(30, self.settings['fontSize']+direction))
        self.apply_settings()

    def change_tab_size(self, direction):
        sizes = (2, 4, 8)
        self.settings['tabSize'] = sizes[(sizes.index(self.settings['tabSize'])+direction) % len(sizes)]
        self.apply_settings()

    def set_indent_tabs(self, enabled):
        self.settings['indentWithTabs'] = enabled
        self.apply_settings()

    def prompt_text(self, title, label, value=''):
        dialog = Gtk.Dialog(title=title, transient_for=self.window, modal=True)
        dialog.add_button('_Cancel', Gtk.ResponseType.CANCEL); dialog.add_button('_OK', Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        body = dialog.get_content_area(); body.set_spacing(8); body.set_border_width(12)
        body.pack_start(Gtk.Label(label=label), False, False, 0)
        entry = Gtk.Entry(); entry.set_text(value); entry.set_activates_default(True)
        body.pack_start(entry, False, False, 0); dialog.show_all(); entry.grab_focus()
        response = dialog.run(); text = entry.get_text(); dialog.destroy()
        return text if response == Gtk.ResponseType.OK else None

    def editor_keypress(self, view, event, document):
        key = Gdk.keyval_name(event.keyval)
        control = event.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK)
        if control or not self.settings.get('autoClose') or key not in ('parenleft','bracketleft','braceleft','quotedbl','apostrophe','parenright','bracketright','braceright'):
            return False
        buffer = document.buffer
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        char = chr(Gdk.keyval_to_unicode(event.keyval))
        if char in ')]}\"\'' and cursor.get_char() == char and not buffer.get_selection_bounds():
            cursor.forward_char(); buffer.place_cursor(cursor); return True
        if char in ')]}': return False
        # Let GTK insert quotes inside strings and comments normally.
        if not buffer.get_selection_bounds() and (buffer.iter_has_context_class(cursor, 'string') or buffer.iter_has_context_class(cursor, 'comment')):
            return False
        opening = {'parenleft':'(', 'bracketleft':'[', 'braceleft':'{', 'quotedbl':'"', 'apostrophe':"'"}[key]
        closing = {'(':')', '[':']', '{':'}', '"':'"', "'":"'"}[opening]
        selection = buffer.get_selection_bounds()
        if selection:
            start, end = selection; offset = start.get_offset(); selected = buffer.get_text(start, end, True)
            self.replace_range(document, start, end, opening+selected+closing)
            buffer.select_range(buffer.get_iter_at_offset(offset+1+len(selected)), buffer.get_iter_at_offset(offset+1))
        else:
            cursor = buffer.get_iter_at_mark(buffer.get_insert()); offset = cursor.get_offset()
            buffer.begin_user_action(); buffer.insert(cursor, opening+closing); buffer.place_cursor(buffer.get_iter_at_offset(offset+1)); buffer.end_user_action()
        return True

    def window_keypress(self, _window, event):
        key = Gdk.keyval_name(event.keyval)
        if key == 'Escape':
            self.search_bar.hide()
            if self.active: self.active.view.grab_focus()
            return True
        if key == 'F3':
            self.find_next(bool(event.state & Gdk.ModifierType.SHIFT_MASK)); return True
        if key in ('Tab', 'ISO_Left_Tab') and event.state & Gdk.ModifierType.CONTROL_MASK:
            self.switch_tab(-1 if event.state & Gdk.ModifierType.SHIFT_MASK else 1)
            return True
        # Keep native editing in search/replacement entries. Editor shortcuts
        # must run before GtkSourceView's competing built-in key bindings.
        if isinstance(self.window.get_focus(), Gtk.Entry):
            mods = event.state & Gtk.accelerator_get_default_mod_mask()
            if mods in (Gdk.ModifierType.CONTROL_MASK,
                        Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK):
                if key.lower() in ('a', 'c', 'x', 'v', 'z', 'y', 'insert', 'delete'):
                    self.window.propagate_key_event(event)
                    return True
        return self.window.activate_key(event)

    def switch_tab(self, direction):
        count = len(self.documents)
        if count:
            self.notebook.set_current_page((self.notebook.get_current_page() + direction) % count)
            self.active.view.grab_focus()

    def record_insertion(self, buffer, iterator, text, _length, document):
        if self.recording and not self.replaying:
            cursor = buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
            self.macro.append({'type':'insert', 'offset':iterator.get_offset()-cursor, 'text':text})
            self.bound_macro()

    def record_deletion(self, buffer, start, end, document):
        if self.recording and not self.replaying:
            cursor = buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
            self.macro.append({'type':'delete', 'offset':start.get_offset()-cursor, 'length':end.get_offset()-start.get_offset()})
            self.bound_macro()

    def bound_macro(self):
        if len(self.macro) >= 2000:
            self.recording = False
            self.show_status_message('Stopped recording at the 2,000 step limit.')

    def toggle_recording(self, *_):
        self.recording = not self.recording
        if self.recording: self.macro = []
        else: self.settings['macro'] = self.macro; self.schedule_recovery()
        self.show_status_message('Recording text edits…' if self.recording else 'Saved %d macro steps.' % len(self.macro))

    def play_macro(self, *_):
        if self.recording: self.toggle_recording()
        steps = self.macro or self.settings.get('macro', [])
        if not steps: self.show_status_message('Record a macro first.'); return
        buffer = self.current().buffer
        self.replaying = True; buffer.begin_user_action()
        try:
            for step in steps[:2000]:
                cursor = buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
                position = max(0, min(buffer.get_char_count(), cursor+int(step.get('offset', 0))))
                start = buffer.get_iter_at_offset(position)
                if step.get('type') == 'insert':
                    value = str(step.get('text', '')); buffer.insert(start, value)
                    buffer.place_cursor(buffer.get_iter_at_offset(position+len(value)))
                elif step.get('type') == 'delete':
                    buffer.delete(start, buffer.get_iter_at_offset(min(buffer.get_char_count(), position+max(0, int(step.get('length', 0))))))
                    buffer.place_cursor(buffer.get_iter_at_offset(position))
        finally:
            buffer.end_user_action(); self.replaying = False

    def choose_folder(self, *_):
        dialog = Gtk.FileChooserNative.new('Open local workspace folder', self.window, Gtk.FileChooserAction.SELECT_FOLDER, '_Open', '_Cancel')
        try:
            if dialog.run() == Gtk.ResponseType.ACCEPT: self.load_folder(Path(dialog.get_filename()).absolute().as_uri())
        finally:
            dialog.destroy()

    def load_folder(self, uri):
        path = core.local_path(uri)
        self.settings.update(folderUri=uri, folderName=path.name or str(path))
        self.folder_tree.clear(); self.fill_folder(uri, None)
        self.folder_panel.set_no_show_all(False); self.folder_panel.show_all(); self.folder_panel.set_no_show_all(True)
        self.schedule_recovery()

    def fill_folder(self, uri, parent):
        listing = core.list_folder(self.settings['folderUri'], uri)
        for entry in listing['entries']:
            iterator = self.folder_tree.append(parent, [('▸ ' if entry['directory'] else '  ')+entry['name'], entry['uri'], entry['directory']])
            if entry['directory']: self.folder_tree.append(iterator, ['Loading…', '', False])

    def folder_row_activated(self, view, path, _column):
        iterator = self.folder_tree.get_iter(path)
        name, uri, directory = self.folder_tree[iterator]
        if not uri: return
        if directory:
            child = self.folder_tree.iter_children(iterator)
            if child and not self.folder_tree[child][1]:
                self.folder_tree.remove(child)
                try: self.fill_folder(uri, iterator)
                except (OSError, ValueError) as error: self.show_error(str(error))
            view.expand_row(path, False)
        else:
            try: self.open_document(uri)
            except (OSError, ValueError) as error: self.show_error(str(error))

    def toggle_folder(self, *_):
        if self.folder_panel.get_visible(): self.folder_panel.hide()
        elif self.settings.get('folderUri'):
            try: self.load_folder(self.settings['folderUri'])
            except (OSError, ValueError) as error: self.show_error(str(error))
        else: self.choose_folder()

    def find_in_files(self, *_):
        if not self.settings.get('folderUri'): self.choose_folder()
        if not self.settings.get('folderUri'): return
        query = self.prompt_text('Find in local files', 'Search text (uses the search bar’s case and regex options)', self.search_entry.get_text())
        if not query: return
        self.search_entry.set_text(query)
        try: pattern = self.search_pattern()
        except re.error as error: self.show_error(str(error)); return
        root = self.settings['folderUri']
        self.show_status_message('Searching local files…')
        def worker():
            try:
                batch = core.search_candidates(root); rows = []
                for file in batch['candidates']:
                    for number, line in enumerate(file['text'].splitlines(), 1):
                        if pattern.search(line): rows.append((file['name']+':'+str(number)+'   '+line[:180], file['uri'], number))
                        if len(rows) >= 200: break
                    if len(rows) >= 200: break
                GLib.idle_add(self.show_results, rows, batch)
            except (OSError, ValueError) as error: GLib.idle_add(self.show_error, str(error))
        threading.Thread(target=worker, daemon=True).start()

    def find_in_tabs(self, *_):
        if not self.search_entry.get_text(): self.show_search(); return
        try: pattern = self.search_pattern()
        except re.error as error: self.show_status_message(str(error)); return
        dialog = Gtk.Dialog(title='Find in all open tabs', transient_for=self.window)
        dialog.add_button('_Close', Gtk.ResponseType.CLOSE)
        store = Gtk.ListStore(str, int, int)
        for index, document in enumerate(self.documents):
            for line, value in enumerate(document.text().splitlines(), 1):
                if pattern.search(value): store.append([document.name+':'+str(line)+'   '+value[:160], index, line])
                if len(store) >= 500: break
            if len(store) >= 500: break
        tree = Gtk.TreeView(model=store)
        tree.append_column(Gtk.TreeViewColumn('Double-click to open the match', Gtk.CellRendererText(), text=0))
        def activate(_view, path, _column):
            row = store[path]; self.notebook.set_current_page(row[1]); self.select_line(self.documents[row[1]], row[2]); dialog.destroy()
        tree.connect('row-activated', activate)
        scroll = Gtk.ScrolledWindow(); scroll.add(tree); dialog.get_content_area().add(scroll)
        dialog.set_default_size(800, 420); dialog.connect('response', lambda *_: dialog.destroy()); dialog.show_all()

    def show_results(self, rows, batch):
        if self.closing: return False
        dialog = Gtk.Dialog(title='Find in files — %d matching lines' % len(rows), transient_for=self.window)
        dialog.add_button('_Close', Gtk.ResponseType.CLOSE)
        store = Gtk.ListStore(str, str, int)
        for row in rows: store.append(row)
        tree = Gtk.TreeView(model=store)
        tree.append_column(Gtk.TreeViewColumn('Double-click a match to open the file', Gtk.CellRendererText(), text=0))
        def activated(_view, path, _column):
            try:
                row = store[path]; document = self.open_document(row[1]); self.select_line(document, row[2]); dialog.destroy()
            except (OSError, ValueError) as error: self.show_error(str(error))
        tree.connect('row-activated', activated)
        scroll = Gtk.ScrolledWindow(); scroll.add(tree)
        dialog.get_content_area().pack_start(Gtk.Label(label='%d files scanned · %d skipped%s' % (batch['files'], batch['skipped'], ' · limit reached' if batch['limited'] or len(rows) == 200 else '')), False, False, 8)
        dialog.get_content_area().pack_start(scroll, True, True, 0)
        dialog.set_default_size(800, 420); dialog.connect('response', lambda *_: dialog.destroy()); dialog.show_all()
        self.show_status_message('%d matching lines in local files.' % len(rows))
        return False

    def reload_current(self, *_):
        document = self.current()
        if not document or not document.uri: return
        if document.dirty() and self.confirm('Discard edits and reload from disk?') != Gtk.ResponseType.YES: return
        try:
            payload = core.opened_document(document.uri)
            document.buffer.begin_not_undoable_action(); document.buffer.set_text(payload['text']); document.buffer.end_not_undoable_action()
            document.encoding = payload['encoding']; document.eol = payload['eol']; document.fingerprint = payload['fingerprint']; document.mark_clean()
        except (OSError, ValueError) as error: self.show_error(str(error))

    def reload_encoding(self, *_):
        document = self.current()
        if not document or not document.uri: return
        if document.dirty(): self.show_status_message('Save or discard edits before changing the reload encoding.'); return
        dialog = Gtk.Dialog(title='Reload with encoding', transient_for=self.window, modal=True)
        dialog.add_button('_Cancel', Gtk.ResponseType.CANCEL); dialog.add_button('_Reload', Gtk.ResponseType.OK)
        combo = Gtk.ComboBoxText()
        for name in core.ENCODINGS: combo.append(name, name)
        combo.set_active_id(document.encoding)
        dialog.get_content_area().pack_start(combo, False, False, 12)
        dialog.show_all(); response = dialog.run(); value = combo.get_active_id(); dialog.destroy()
        if response == Gtk.ResponseType.OK and value:
            try: self.open_document(document.uri, value)
            except (OSError, ValueError) as error: self.show_error(str(error))

    def remember_file(self, document):
        if document.uri:
            self.settings['recent'] = ([{'name':document.name, 'uri':document.uri}] + [entry for entry in self.settings.get('recent', []) if isinstance(entry, dict) and entry.get('uri') != document.uri])[:15]

    def show_recent(self, *_):
        entries = [entry for entry in self.settings.get('recent', []) if isinstance(entry, dict) and isinstance(entry.get('uri'), str)]
        if not entries: self.show_status_message('No recently opened files.'); return
        dialog = Gtk.Dialog(title='Recent files', transient_for=self.window, modal=True)
        dialog.add_button('_Cancel', Gtk.ResponseType.CANCEL); dialog.add_button('_Open', Gtk.ResponseType.OK)
        combo = Gtk.ComboBoxText()
        for entry in entries: combo.append(entry['uri'], entry.get('name') or entry['uri'])
        combo.set_active(0); dialog.get_content_area().pack_start(combo, False, False, 12)
        dialog.show_all(); response = dialog.run(); uri = combo.get_active_id(); dialog.destroy()
        if response == Gtk.ResponseType.OK and uri:
            try: self.open_document(uri)
            except (OSError, ValueError) as error: self.show_error(str(error))

    def save_all(self, *_):
        for document in list(self.documents):
            if (document.dirty() or not document.uri) and not self.save_document(document): break

    def show_features(self, *_):
        self.info('Supported Linux features', 'Tabs, syntax highlighting, automatic language detection, undo/redo, line numbers, word completion, auto-indent and brackets, comments, line transforms, folding, bookmarks, split views, macros, local file/folder dialogs, folder search, literal/regex search and replacement, encoding and line-ending controls, light/dark themes, wrap, zoom, and unsaved-work recovery.\n\nNotepad++ plugins, language servers and code execution are not included.')

    def show_shortcuts(self, *_):
        self.info('Keyboard shortcuts', 'Ctrl+N New    Ctrl+O Open    Ctrl+S Save\nCtrl+Shift+S Save As    Ctrl+W Close tab\nCtrl+Z Undo    Ctrl+Y / Ctrl+Shift+Z Redo\nCtrl+Tab Next tab    Ctrl+Shift+Tab Previous tab\nCtrl+F Find    Ctrl+H Replace    Ctrl+G Go to line\nF3 Next match    Shift+F3 Previous match\nCtrl+D Duplicate line    Ctrl+J Join lines\nCtrl+/ Toggle comment    Alt+↑/↓ Move lines\nCtrl+F2 Bookmark    F2 Next bookmark\nCtrl+Space Complete word\nCtrl++ / Ctrl+= Zoom in    Ctrl+- Zoom out\nCtrl+0 Reset zoom    Ctrl+keypad +/- Zoom\nCtrl+Shift+F Search local files\nCtrl+Shift+R Record macro    Ctrl+Shift+P Play\nEscape Close search    Ctrl+Q Quit')

    def info(self, title, text):
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=Gtk.MessageType.INFO, buttons=Gtk.ButtonsType.CLOSE, text=title)
        dialog.format_secondary_text(text); dialog.run(); dialog.destroy()

    def destroyed(self, *_):
        self.closing = True
        if self.recovery_source: GLib.source_remove(self.recovery_source); self.recovery_source = None
        if Gtk.main_level(): Gtk.main_quit()
