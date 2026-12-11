#!/usr/bin/env python3
"""Regressions for real keyboard input and file forwarding between launches.

Run with: dbus-run-session -- xvfb-run -a python3 native/linux/interaction-test.py
Requires xdotool for X11 keyboard events; profiles and files stay in temporary dirs.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
TEST_HOME = Path(os.environ.get('ANOTEP_TEST_HOME', str(Path(__file__).resolve().parent)))
ASSETS = TEST_HOME / 'assets' if os.environ.get('ANOTEP_TEST_HOME') else ROOT / 'app/src/main/assets'
sys.path.insert(0, str(TEST_HOME))
spec = importlib.util.spec_from_file_location('anotep_host', TEST_HOME / 'main.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
host.load_gui()
if not host.Gtk.init_check()[0]:
    raise SystemExit('Interaction tests need an X11 display (use xvfb-run).')
from gi.repository import GdkX11  # Enables get_xid() for the test window.


def pump():
    deadline = time.monotonic() + .08
    while time.monotonic() < deadline:
        while host.Gtk.events_pending():
            host.Gtk.main_iteration_do(False)
        time.sleep(.002)


def press(key):
    subprocess.run(['xdotool', 'key', '--clearmodifiers', key], check=True)
    pump()


class InteractionTests(unittest.TestCase):
    def test_keyboard_shortcuts(self):
        with tempfile.TemporaryDirectory(prefix='anotep-keyboard-') as profile:
            editor = host.Editor(ASSETS, profile)
            editor.window.show_all()
            pump()
            subprocess.run(['xdotool', 'windowfocus', '--sync',
                            str(editor.window.get_window().get_xid())], check=True)
            try:
                editor.active.view.grab_focus()
                for chord, size in [('ctrl+equal', 15), ('ctrl+plus', 16),
                                    ('ctrl+minus', 15), ('ctrl+underscore', 14), ('ctrl+0', 14)]:
                    press(chord)
                    self.assertEqual(editor.settings['fontSize'], size, chord)
                # Send physical keypad keys: xdotool's symbol lookup can add
                # Alt on Xvfb when a keypad symbol occurs in several XKB levels.
                for name, size in [('KP_Add', 15), ('KP_Subtract', 14)]:
                    keys = host.Gdk.Keymap.get_for_display(host.Gdk.Display.get_default()).get_entries_for_keyval(
                        host.Gdk.keyval_from_name(name))[1]
                    code = str(keys[0].keycode)
                    subprocess.run(['xdotool', 'keydown', 'Control_L', 'keydown', code,
                                    'keyup', code, 'keyup', 'Control_L'], check=True)
                    pump()
                    self.assertEqual(editor.settings['fontSize'], size, name)
                press('ctrl+n')
                self.assertEqual(len(editor.documents), 2)
                for chord, index in [('ctrl+Tab', 0), ('ctrl+shift+Tab', 1),
                                     ('ctrl+Page_Down', 0), ('ctrl+Page_Up', 1)]:
                    press(chord)
                    self.assertEqual(editor.notebook.get_current_page(), index, chord)
                document = editor.active
                document.buffer.set_text('first\nsecond')
                document.buffer.place_cursor(document.buffer.get_start_iter())
                for chord, expected in [('ctrl+d', 'first\nfirst\nsecond'),
                                        ('ctrl+z', 'first\nsecond'),
                                        ('ctrl+y', 'first\nfirst\nsecond'),
                                        ('ctrl+z', 'first\nsecond'),
                                        ('ctrl+shift+z', 'first\nfirst\nsecond')]:
                    press(chord)
                    self.assertEqual(document.text(), expected, chord)
                press('ctrl+f')
                self.assertTrue(editor.search_bar.get_visible())
                editor.search_entry.set_text('search query')
                editor.search_entry.grab_focus()
                press('ctrl+a')
                self.assertEqual(editor.search_entry.get_selection_bounds(), (0, 12))
                self.assertFalse(document.buffer.get_selection_bounds())
                press('Escape')
                self.assertFalse(editor.search_bar.get_visible())
                press('ctrl+h')
                self.assertTrue(editor.replace_row.get_visible())
                press('Escape')
                editor.toggle_split()
                document.clone.grab_focus()
                press('ctrl+equal')
                self.assertEqual(editor.settings['fontSize'], 15)
                self.assertEqual(document.clone.get_pango_context().get_font_description().get_size(),
                                 15 * host.Pango.SCALE)
                editor.toggle_split()
                saved = Path(profile) / 'saved.txt'
                document.uri = saved.as_uri()
                press('ctrl+s')
                self.assertEqual(saved.read_bytes(), b'first\r\nfirst\r\nsecond')
                press('ctrl+w')
                self.assertEqual(len(editor.documents), 1)
            finally:
                editor.window.destroy()

    def test_files_reuse_running_window(self):
        with tempfile.TemporaryDirectory(prefix='anotep-launches-') as temporary:
            root = Path(temporary)
            profile = root / 'profile'
            files = [root / name for name in ('first.txt', 'two # ü.txt', 'third.txt')]
            for index, file in enumerate(files):
                file.write_text('file %d 🐧' % index)
            launcher = TEST_HOME / 'anotep'
            command = ([str(launcher)] if launcher.is_file() else ['/usr/bin/python3', str(TEST_HOME / 'main.py')])
            command += ['--assets', str(ASSETS), '--profile', str(profile)]
            with (root / 'process.log').open('w+') as log:
                process = subprocess.Popen(command + [str(files[0])], stdout=log, stderr=log)

                def state():
                    try:
                        return json.loads((profile / 'workspace.json').read_text())
                    except (OSError, ValueError):
                        return {}

                def wait_for(predicate):
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        self.assertIsNone(process.poll(), 'Original editor must keep running')
                        current = state()
                        if predicate(current):
                            return current
                        time.sleep(.05)
                    self.fail('Timed out waiting for forwarded files: ' + repr(state()))

                try:
                    wait_for(lambda value: len(value.get('documents', [])) == 1)
                    result = subprocess.run(command + [files[1].name, files[2].as_uri()],
                                            cwd=root, stdout=log, stderr=log, timeout=15)
                    self.assertEqual(result.returncode, 0)
                    current = wait_for(lambda value: len(value.get('documents', [])) == 3)
                    self.assertEqual([d['text'] for d in current['documents']],
                                     ['file %d 🐧' % i for i in range(3)])
                    self.assertEqual(current['activeId'], current['documents'][2]['id'])
                    # Reopening a file selects its existing tab; a bare launch
                    # presents the same window and retains the selected tab.
                    for arguments in ([str(files[0])], []):
                        result = subprocess.run(command + arguments, stdout=log, stderr=log, timeout=15)
                        self.assertEqual(result.returncode, 0)
                        current = wait_for(lambda value: value.get('activeId') == current['documents'][0]['id'])
                        self.assertEqual(len(current['documents']), 3)
                    windows = subprocess.check_output(['xdotool', 'search', '--onlyvisible',
                                                       '--class', '^AnoteP$'], text=True).split()
                    self.assertEqual(len(windows), 1, 'All launches must share one editor window')
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    log.seek(0)
                    output = log.read()
                    self.assertNotIn('Traceback', output, output)


if __name__ == '__main__':
    unittest.main(verbosity=2, warnings='ignore')
