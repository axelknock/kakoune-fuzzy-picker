"""Exercise native results, prompt transitions, previews, and client isolation."""

import fcntl
import json
import os
from pathlib import Path
import pty
import shlex
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import uuid

from support import quote, wait_for


def run(kak, kakrc):
    with tempfile.TemporaryDirectory(prefix='native-picker-test-') as directory:
        root = Path(directory).resolve()
        config = root / 'config/kak'
        config.mkdir(parents=True)
        (config / 'kakrc').symlink_to(kakrc)
        project = root / 'project'
        project.mkdir()
        nested = project / 'sub'
        nested.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        (project / '.gitignore').write_text('ignored-marker\n')
        (project / 'ignored-marker').touch()
        (project / '.hidden-marker').touch()
        source = nested / 'origin.txt'
        source.write_text('original\nsecond\nthird\n')
        files = [project / "picked_'one.txt", project / 'picked_β\n \t\x01two.txt']
        for path in files:
            path.write_text('PREVIEW_MARKER\n')
        session = 'native-picker-' + uuid.uuid4().hex[:10]
        env = dict(os.environ, XDG_CONFIG_HOME=str(config.parent), TERM='xterm-256color')
        ready, result, error = (root / name for name in ('ready', 'result', 'error'))
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 35, 150, 0, 0))
        def terminal_session():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        process = subprocess.Popen([kak, '-s', session, '-e',
                                    f'rename-client picker; edit {quote(source)}; select 2.1,2.3 1.1,1.3; echo -to-file {quote(ready)} ready'],
                                   cwd=nested, env=env, stdin=slave, stdout=slave, stderr=slave, preexec_fn=terminal_session)
        output = bytearray()

        def drain():
            try:
                while chunk := os.read(master, 65536):
                    output.extend(chunk)
            except OSError:
                pass

        threading.Thread(target=drain, daemon=True).start()

        def send(commands, client='picker'):
            subprocess.run([kak, '-p', session], input=f'evaluate-commands -client {quote(client)} %{{ try %{{ {commands} }} catch %{{ echo -to-file {quote(error)} %val{{error}} }} }}\n', text=True, check=True)

        def get(value, client='picker'):
            result.unlink(missing_ok=True)
            send(f'echo -to-file {quote(result)} -- {value}', client)
            wait_for(result.exists)
            return result.read_text().rstrip('\n')

        args_file = root / 'args.json'
        dump = ('import json, sys; from pathlib import Path; '
                'path = Path(sys.argv[1]); temp = path.with_suffix(".tmp"); '
                'temp.write_text(json.dumps(sys.argv[2:])); temp.replace(path)')
        capture_command = (
            f'define-command -params 0.. snapshot-picker-args %{{ evaluate-commands %sh{{ '
            f'python3 -c {shlex.quote(dump)} {shlex.quote(str(args_file))} "$@" }} }}; '
            'define-command -params 0.. forward-picker-args %{ snapshot-picker-args %arg{@} }'
        )

        def result_paths(client='picker'):
            args_file.unlink(missing_ok=True)
            send('forward-picker-args %opt{native_picker_results}', client)
            wait_for(args_file.exists)
            return json.loads(args_file.read_text())

        def displayed_paths():
            body = root / 'displayed'
            body.unlink(missing_ok=True)
            send(f'evaluate-commands -draft %{{ execute-keys %{{%}}; '
                 f'echo -to-file {quote(body)} %val{{selection}} }}')
            wait_for(body.exists)
            return [str(project / json.loads('"' + row + '"'))
                    for row in body.read_text().splitlines()]

        def keys(value):
            os.write(master, value)

        def filtered(query, count):
            keys(query)
            wait_for(lambda: get('%opt{native_picker_status}').startswith(f'{count} / {count}'))

        other = None
        try:
            wait_for(ready.exists)
            send(capture_command)
            assert result_paths() == []
            keys(b' f')
            send('nop')
            assert get('%val{buffile}') == str(source), 'Space f must remain unbound'
            send('native-picker-files')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('5 / 5'))
            wait_for(lambda: '1.1,1.' in get('%opt{native_picker_active_row}'))
            keys(b'\x0e')
            wait_for(lambda: '2.1,2.' in get('%opt{native_picker_active_row}'))
            keys(b'\x10')
            wait_for(lambda: '1.1,1.' in get('%opt{native_picker_active_row}'))
            assert get('%opt{native_picker_query}') == '#'
            keys(b'sub/origin')
            wait_for(lambda: get('%opt{native_picker_query}') == '#sub/origin')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            keys(b'\x15sub/origin')
            wait_for(lambda: get('%opt{native_picker_query}') == 'sub/origin')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            keys(b'\x15[#')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('Invalid regex:'))
            assert get('%opt{native_picker_rows}') == '0'
            assert result_paths() == []
            keys(b'\x15picked_#one')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys(b'i')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'true')
            assert get('%opt{native_picker_query}') == 'picked_#one'
            keys(b'\x15' + rb'^sub/origin#origin')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            keys(b'\x15#')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('5 / 5'))
            keys(b'\x15' + rb'\t\x01#')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            assert result_paths() == [str(files[1])]
            keys(b'\x15#')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('5 / 5'))
            print('PASS: regex matches raw name characters rather than display escapes')
            print('PASS: active row, trailing prompt cursor, composed filtering, invalid-pattern recovery, and prompt roundtrip')
            send('execute-keys .hidden-marker')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            send('execute-keys <esc>; native-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('native-picker-files ' + quote(nested))
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            send('execute-keys <esc>; native-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            print('PASS: explicit command, Git root, ignore rules, hidden files and directory override')
            empty = root / 'empty'
            empty.mkdir()
            send('native-picker-files ' + quote(empty))
            wait_for(lambda: get('%opt{native_picker_status}').startswith('0 / 0'))
            assert result_paths() == []
            send('execute-keys <esc>; native-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('set-option buffer native_picker_limit 1; native-picker-files')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 5'))
            assert len(result_paths()) == 1
            assert result_paths() == displayed_paths()
            send('execute-keys <esc>; native-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('unset-option buffer native_picker_limit')
            original = get('%val{selections_desc} %val{selection_desc}')
            other = subprocess.Popen([kak, '-c', session, '-ui', 'dummy', '-e', f'rename-client observer; edit {quote(source)}'],
                                     env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            keys(b':native-picker-files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*native-picker-'))
            filtered(b'picked_', 2)
            displayed = displayed_paths()
            assert result_paths() == displayed
            assert set(displayed) == set(map(str, files))
            assert b'PREVIEW_MARKER' not in output
            send('native-picker-toggle-preview')
            wait_for(lambda: b'PREVIEW_MARKER' in output)
            assert get('%val{buffile}', 'observer') == str(source)
            owner_buffer = get('%val{bufname}')
            send('native-picker-files', 'observer')
            wait_for(lambda: get('%val{bufname}', 'observer').startswith('*native-picker-'))
            assert get('%val{bufname}', 'observer') != owner_buffer
            send('execute-keys origin', 'observer')
            wait_for(lambda: get('%opt{native_picker_status}', 'observer').startswith('1 / 1'))
            assert get('%opt{native_picker_query}') == '#picked_'
            assert result_paths('observer') == [str(source)]
            assert result_paths() == displayed
            print('PASS: live result args preserve exact paths, display order, cap, and buffer isolation')
            send('execute-keys <esc>; native-picker-cancel', 'observer')
            wait_for(lambda: get('%val{buffile}', 'observer') == str(source))
            before = get('%val{cursor_line}')
            keys(b'\x0e')
            wait_for(lambda: get('%val{cursor_line}') != before)
            keys(b'\x10')
            wait_for(lambda: get('%val{cursor_line}') == before)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            assert 'NativePickerActiveRow' not in get('%opt{native_picker_active_row}')
            revision = get('%opt{native_picker_revision}')
            keys(b'j')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            keys(b'k')
            wait_for(lambda: get('%val{cursor_line}') == '1')
            keys(b'j')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            time.sleep(0.2)
            assert 'NativePickerActiveRow' not in get('%opt{native_picker_active_row}')
            assert get('%opt{native_picker_revision}') == revision
            picked_selection = get('%val{selections_desc} %val{selection_desc}')
            keys(b'i')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'true')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('2 / 2'))
            assert get('%opt{native_picker_query}') == '#picked_'
            assert get('%opt{native_picker_revision}') == revision
            assert get('%val{selections_desc} %val{selection_desc}') == picked_selection
            assert '2.1,2.' in get('%opt{native_picker_active_row}')
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys(b'\x1b')
            wait_for(lambda: get('%val{buffile}') == str(source))
            assert get('%val{selections_desc} %val{selection_desc}') == original
            print('PASS: fuzzy default, Ctrl+n/p, Escape freezes, i resumes, cancel restores selections')

            keys(b':native-picker-files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*native-picker-'))
            filtered(b'picked_', 2)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys(b'j')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            send('evaluate-commands -draft %{ execute-keys x; set-option buffer native_picker_target %val{selection} }')
            chosen = json.loads('"' + get('%opt{native_picker_target}') + '"')
            keys(b'i')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('2 / 2'))
            keys(b'\r')
            wait_for(lambda: get('%val{buffile}') == str(project / chosen))
            send('edit ' + quote(source))

            keys(b':native-picker-files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*native-picker-'))
            filtered(b'picked_', 2)
            keys(b'\x0e')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            filtered(b'one', 1)
            assert get('%val{cursor_line}') == '1'
            assert '1.1,1.' in get('%opt{native_picker_active_row}')
            keys(b'\r')
            wait_for(lambda: get('%val{buffile}') == str(files[0]))
            send('edit ' + quote(source))
            print('PASS: Enter opens the preserved selection; a query edit selects its first match')

            keys(b':native-picker-files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*native-picker-'))
            filtered(b'picked_', 2)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            send('select 2.1,2.1 1.1,1.1')
            send('evaluate-commands -draft %{ execute-keys x; set-option buffer native_picker_target %val{selection} }')
            main = json.loads('"' + get('%opt{native_picker_target}') + '"')
            keys(b'\r')
            wait_for(lambda: all(path.name in get('%val{buflist}') for path in files))
            assert get('%val{buffile}') == str(project / main), main
            assert get('%val{buffile}', 'observer') == str(source)
            print('PASS: multiple native selections, main entry visible, unusual filenames, client isolation')

            # Listing a file does not keep it from being moved or deleted
            # before the user opens the selected rows.
            send('edit ' + quote(source))
            for suffix in ('a', 'b'):
                (project / f'vanishing-{suffix}').touch()
            send('native-picker-files')
            wait_for(lambda: get('%val{bufname}').startswith('*native-picker-'))
            filtered(b'vanishing-', 2)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            first, second = map(Path, result_paths())
            second.unlink()
            picker_name = get('%val{bufname}')
            send('select 2.1,2.1 1.1,1.1; native-picker-accept')
            wait_for(lambda: first.name in get('%val{buflist}'))
            wait_for(lambda: b'No such file' in output or b'file not found' in output.lower())
            assert get('%val{bufname}') == picker_name
            send('select 1.1,1.1; native-picker-accept')
            wait_for(lambda: get('%val{buffile}') == str(first))
            first.unlink()
            print('PASS: a missing file reports the error in the picker and allows retry')

            bad = os.fsencode(project) + b"/invalid-\xff.txt"
            with open(bad, 'wb') as stream:
                stream.write(b'fixture')
            keys(b':native-picker-files\r')
            wait_for(lambda: 'filename is not valid UTF-8' in get('%opt{native_picker_status}'))
            wait_for(lambda: b'File picker failed' in output)
            assert r'\xff' in get('%opt{native_picker_status}')
            assert get('%opt{native_picker_rows}') == '0'
            keys(b'picked_')
            wait_for(lambda: get('%opt{native_picker_query}') == '#picked_')
            assert 'File listing failed' in get('%opt{native_picker_status}')
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            assert 'File listing failed' in get('%opt{native_picker_status}')
            keys(b'\x1b')
            wait_for(lambda: not get('%val{bufname}').startswith('*native-picker-'))
            os.unlink(bad)
            print('PASS: invalid UTF-8 fails the entire listing visibly and stays failed while filtering')

            send(f'buffer {quote(source)}')
            send('define-command -params 1.. native-picker-user-snapshot %{ snapshot-picker-args %arg{@} }')
            definition = root / 'workspace-picker.json'
            spec = dict(source='files', preview='file', preview_on_start=True, matching='text',
                        label='Workspace', item='Path',
                        actions={'report': {'command': 'native-picker-user-snapshot'}, 'visit': 'open-file'},
                        default='report')
            definition.write_text(json.dumps(spec))
            send(f'native-picker {quote(definition)} {quote(project)}')
            filtered(b'picked_', 2)
            assert get('%opt{native_picker_title}') == 'Workspace> '
            args_file.unlink(missing_ok=True)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            send('execute-keys -with-maps P')
            wait_for(lambda: int(get('%opt{native_picker_gap_size}')) > 0)
            after = int(get('%opt{native_picker_gap_after}'))
            send(f'select {after + 1}.1,{after + 1}.1')
            send('native-picker-action report')
            time.sleep(0.2)
            assert not args_file.exists()
            assert get('%val{bufname}').startswith('*native-picker-')
            send('execute-keys -with-maps P')
            wait_for(lambda: get('%opt{native_picker_gap_size}') == '0')
            send('select 1.1,1.1 2.1,2.1')
            send('native-picker-action report')
            wait_for(args_file.exists)
            assert sorted(json.loads(args_file.read_text())) == sorted(map(str, files))
            wait_for(lambda: get('%val{buffile}') == str(source))
            args_file.unlink()
            send(f'native-picker {quote(definition)} {quote(project)}')
            filtered(b'picked_', 2)
            keys(b'\r')  # Enter from the prompt uses the definition's default.
            wait_for(args_file.exists)
            assert json.loads(args_file.read_text())[0] in set(map(str, files))
            wait_for(lambda: get('%val{buffile}') == str(source))
            args_file.unlink()
            send(f'native-picker {quote(definition)} {quote(project)}')
            filtered(b'no-such-test-filename', 0)
            keys(b'\r')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            assert not args_file.exists()
            assert get('%val{bufname}').startswith('*native-picker-')
            send('native-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            invalid = dict(spec, actions={'report': {'command': 'echo injected'}})
            definition.write_text(json.dumps(invalid))
            error.unlink(missing_ok=True)
            send(f'native-picker {quote(definition)} {quote(project)}')
            wait_for(error.exists)
            assert 'without arguments' in error.read_text()
            error.unlink()
            print('PASS: explicit definition, custom default and named actions, exact selected values, and safe invalid/preview-only rows')


            keys(b':native-picker-files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*native-picker-'))
            socket_path = Path(get('%opt{native_picker_socket}'))
            send('execute-keys <esc>; quit!')
            wait_for(lambda: not socket_path.exists())
            assert '*native-picker-' not in get('%val{buflist}', 'observer')
            print('PASS: independent simultaneous pickers and disconnect cleanup')
            assert not error.exists(), error.read_text()
        finally:
            if sys.exc_info()[0]:
                print(bytes(output)[-5000:], file=sys.stderr)
                if error.exists():
                    print(error.read_text(), file=sys.stderr)
                debug = root / 'debug'
                send(f'buffer *debug*; write! {quote(debug)}')
                time.sleep(0.1)
                if debug.exists():
                    print(debug.read_text()[-5000:], file=sys.stderr)
            subprocess.run([kak, '-p', session], input='kill!\n', text=True)
            for child in (other, process):
                if child:
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
            os.close(master)
            os.close(slave)


if __name__ == '__main__':
    run(sys.argv[1], Path(sys.argv[2]))
