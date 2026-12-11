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
