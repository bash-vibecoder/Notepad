#!/usr/bin/env python3
"""Exercise the native GTK editor and its local file/recovery path."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
HOME = Path(os.environ.get('ANOTEP_TEST_HOME', str(Path(__file__).resolve().parent)))
sys.path.insert(0, str(HOME))
spec = importlib.util.spec_from_file_location('anotep_host', HOME / 'main.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
host.load_gui()
if not host.Gtk.init_check()[0]:
    raise SystemExit('GTK smoke test needs a display (use xvfb-run).')


def check(actual, expected, label):
    assert actual == expected, f'{label}: {actual!r} != {expected!r}'
    print('PASS ' + label, flush=True)


def main():
    assets = HOME / 'assets' if os.environ.get('ANOTEP_TEST_HOME') else ROOT / 'app/src/main/assets'
    with tempfile.TemporaryDirectory(prefix='anotep-native-test-') as temporary:
        root = Path(temporary)
        source = root / 'original.txt'
        saved = root / 'saved.txt'
        profile = root / 'profile'
        source.write_bytes(b'\xef\xbb\xbf' + 'Hello 🐧\r\nsecond line\r\n'.encode())
        editor = host.Editor(assets, profile)
        editor.window.show_all()
        try:
            check(editor.active.text(), '', 'Empty initial document')
            editor.open_document(source.as_uri())
            check(editor.active.text(), 'Hello 🐧\nsecond line\n', 'Native open preserves Unicode')
            check(editor.active.encoding, 'UTF-8-BOM', 'UTF-8 BOM detected')
            check(editor.active.eol, 'CRLF', 'CRLF detected')
            editor.active.buffer.set_text('edited 🐧\nline\n')
            editor.active.uri = saved.as_uri()
            check(editor.save_current(), True, 'Save succeeds')
            check(saved.read_bytes(), b'\xef\xbb\xbf' + 'edited 🐧\r\nline\r\n'.encode(), 'Save preserves BOM and CRLF')
            editor.active.buffer.set_text('recovered 🐧')
            editor.persist()
            state = json.loads((profile / 'workspace.json').read_text())
            check(state['documents'][0]['text'], 'recovered 🐧', 'Recovery snapshot stores latest edit')
        finally:
            editor.window.destroy()
        restored = host.Editor(assets, profile)
        try:
            check(restored.active.text(), 'recovered 🐧', 'Recovery restores unsaved text')
            editing = restored.add_document({'name': 'sample.py', 'text': 'def greet(name):\n    return "Hello, " + name\n'})
            check(len(restored.tool_buttons), 17, 'All editing toolbar actions are present')
            check(editing.buffer.get_language().get_id(), 'python3', 'Native syntax language auto-detected')
            check(editing.buffer.get_style_scheme().get_id(), 'kate', 'Readable light editor theme')
            editing.buffer.set_text('first\nsecond')
            editing.buffer.place_cursor(editing.buffer.get_start_iter())
            restored.duplicate_line()
            check(editing.text(), 'first\nfirst\nsecond', 'Duplicate line')
            restored.undo()
            check(editing.text(), 'first\nsecond', 'Native undo')
            restored.redo()
            check(editing.text(), 'first\nfirst\nsecond', 'Native redo')
            editing.buffer.set_text('cat 12 dog 34')
            restored.set_search_option('searchRegex', True)
            restored.search_entry.set_text('(\\w+) (\\d+)')
            editing.buffer.place_cursor(editing.buffer.get_start_iter())
            check(restored.find_next(), True, 'Regular-expression search')
            restored.replace_entry.set_text('$2:$1')
            check(restored.replace_all(), 2, 'Regex capture-group replace all')
            check(editing.text(), '12:cat 34:dog', 'Regex replacement result')
            editing.buffer.set_text('one\ntwo\nthree')
            editing.buffer.place_cursor(editing.buffer.get_iter_at_line(1))
            restored.toggle_bookmark()
            check(restored.bookmark_lines(editing), [1], 'Line bookmarks')
            restored.macro = [{'type': 'insert', 'offset': 0, 'text': '!'}]
            editing.buffer.place_cursor(editing.buffer.get_end_iter())
            restored.play_macro()
            check(editing.text(), 'one\ntwo\nthree!', 'Recordable text macro playback')
            restored.toggle_split()
            check(editing.clone.get_buffer() is editing.buffer, True, 'Split view shares live document buffer')
            restored.toggle_split()
            editing.buffer.set_text('def greet(name):\n    return name\n')
            editing.buffer.place_cursor(editing.buffer.get_start_iter())
            restored.fold_current()
            check(editing.buffer.get_iter_at_line_offset(1, 4).has_tag(editing.fold_tag), True, 'Fold current code block')
            restored.unfold_all()
            check(editing.buffer.get_iter_at_line_offset(1, 4).has_tag(editing.fold_tag), False, 'Unfold code blocks')
            editing.buffer.set_text('')
            key_event = type('KeyEvent', (), {'keyval': host.Gdk.KEY_parenleft, 'state': host.Gdk.ModifierType(0)})()
            check(restored.editor_keypress(editing.view, key_event, editing), True, 'Automatic paired bracket entry')
            check(editing.text(), '()', 'Automatic matching bracket')
            accelerators = []
            for top in restored.menu_bar.get_children():
                submenu = top.get_submenu()
                if submenu:
                    accelerators.extend(getattr(item, '_accelerator') for item in submenu.get_children()
                                        if getattr(item, '_accelerator', None))
            check(all(host.Gtk.accelerator_parse(value)[0] > 0 for value in accelerators), True, 'Keyboard shortcuts have valid keys')
            reordered = restored.new_document()
            restored.notebook.reorder_child(reordered.host, 0)
            check(restored.documents[0], reordered, 'Tab reordering preserves document mapping')
            restored.load_folder(root.as_uri())
            check(len(restored.folder_tree) > 0, True, 'Local folder browser')
            check(restored.toolbar.get_children()[0].get_allocated_width() > 0, True, 'Toolbar icons render')
        finally:
            restored.window.destroy()
        launcher = HOME / 'anotep'
        command = [str(launcher)] if launcher.is_file() else ['/usr/bin/python3', str(HOME / 'main.py')]
        process = subprocess.Popen(command + ['--version'], stdout=subprocess.PIPE, text=True)
        output, _ = process.communicate(timeout=10)
        check(process.returncode, 0, 'Launcher exits cleanly')
        check(output.strip(), 'AnoteP ' + host.VERSION, 'Launcher version')
        print('Native GTK integration checks passed.', flush=True)


if __name__ == '__main__':
    main()
