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
    with tempfile.TemporaryDirectory(prefix='fuzzy-picker-test-') as directory:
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
        session = 'fuzzy-picker-' + uuid.uuid4().hex[:10]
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
            send('forward-picker-args %opt{fuzzy_picker_results}', client)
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
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith(f'{count} / {count}'))

        other = None
        try:
            wait_for(ready.exists)
            send(capture_command)
            assert result_paths() == []
            keys(b' f')
            send('nop')
            assert get('%val{buffile}') == str(source), 'Space f must remain unbound'
            keys(b':fuzzy-picker fi')
            wait_for(lambda: b'files' in output)
            keys(b'\t\r')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('5 / 5'))
            wait_for(lambda: '1.1,1.' in get('%opt{fuzzy_picker_active_row}'))
            keys(b'\x0e')
            wait_for(lambda: '2.1,2.' in get('%opt{fuzzy_picker_active_row}'))
            keys(b'\x10')
            wait_for(lambda: '1.1,1.' in get('%opt{fuzzy_picker_active_row}'))
            assert get('%opt{fuzzy_picker_query}') == '#'
            keys(b'sub/origin')
            wait_for(lambda: get('%opt{fuzzy_picker_query}') == '#sub/origin')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            keys(b'\x15sub/origin')
            wait_for(lambda: get('%opt{fuzzy_picker_query}') == 'sub/origin')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            keys(b'\x15[#')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('Invalid regex:'))
            assert get('%opt{fuzzy_picker_rows}') == '0'
            assert result_paths() == []
            keys(b'\x15picked_#one')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            keys(b'i')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'true')
            assert get('%opt{fuzzy_picker_query}') == 'picked_#one'
            keys(b'\x15' + rb'^sub/origin#origin')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            keys(b'\x15#')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('5 / 5'))
            keys(b'\x15' + rb'\t\x01#')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            assert result_paths() == [str(files[1])]
            keys(b'\x15#')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('5 / 5'))
            print('PASS: regex matches raw name characters rather than display escapes')
            print('PASS: active row, trailing prompt cursor, composed filtering, invalid-pattern recovery, and prompt roundtrip')
            send('execute-keys .hidden-marker')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            send('execute-keys <esc>; fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('fuzzy-picker files ' + quote(nested))
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            send('execute-keys <esc>; fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            print('PASS: explicit command, Git root, ignore rules, hidden files and directory override')
            empty = root / 'empty'
            empty.mkdir()
            send('fuzzy-picker files ' + quote(empty))
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('0 / 0'))
            assert result_paths() == []
            send('execute-keys <esc>; fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('set-option buffer fuzzy_picker_limit 1; fuzzy-picker files')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('Showing 1/5 results'))
            assert 'Showing 1/5 results (use prefix# to refine)' in get('%opt{fuzzy_picker_status}')
            assert len(result_paths()) == 1
            assert result_paths() == displayed_paths()
            keys(b'\x1b')
            wait_for(lambda: 'Showing 1/5 results (use prefix# to refine)' in get('%opt{fuzzy_picker_status}')
                     and 'Selection mode' in get('%opt{fuzzy_picker_status}'))
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('unset-option buffer fuzzy_picker_limit')
            original = get('%val{selections_desc} %val{selection_desc}')
            other = subprocess.Popen([kak, '-c', session, '-ui', 'dummy', '-e', f'rename-client observer; edit {quote(source)}'],
                                     env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            keys(b':fuzzy-picker files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*fuzzy-picker-'))
            filtered(b'picked_', 2)
            displayed = displayed_paths()
            assert result_paths() == displayed
            assert set(displayed) == set(map(str, files))
            assert b'PREVIEW_MARKER' not in output
            send('fuzzy-picker-toggle-preview')
            wait_for(lambda: b'PREVIEW_MARKER' in output)
            assert get('%val{buffile}', 'observer') == str(source)
            owner_buffer = get('%val{bufname}')
            send('fuzzy-picker files', 'observer')
            wait_for(lambda: get('%val{bufname}', 'observer').startswith('*fuzzy-picker-'))
            assert get('%val{bufname}', 'observer') != owner_buffer
            send('execute-keys origin', 'observer')
            wait_for(lambda: get('%opt{fuzzy_picker_status}', 'observer').startswith('1 / 1'))
            assert get('%opt{fuzzy_picker_query}') == '#picked_'
            assert result_paths('observer') == [str(source)]
            assert result_paths() == displayed
            print('PASS: live result args preserve exact paths, display order, cap, and buffer isolation')
            send('execute-keys <esc>; fuzzy-picker-cancel', 'observer')
            wait_for(lambda: get('%val{buffile}', 'observer') == str(source))
            before = get('%val{cursor_line}')
            keys(b'\x0e')
            wait_for(lambda: get('%val{cursor_line}') != before)
            keys(b'\x10')
            wait_for(lambda: get('%val{cursor_line}') == before)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            assert 'FuzzyPickerActiveRow' not in get('%opt{fuzzy_picker_active_row}')
            revision = get('%opt{fuzzy_picker_revision}')
            keys(b'j')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            keys(b'k')
            wait_for(lambda: get('%val{cursor_line}') == '1')
            keys(b'j')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            time.sleep(0.2)
            assert 'FuzzyPickerActiveRow' not in get('%opt{fuzzy_picker_active_row}')
            assert get('%opt{fuzzy_picker_revision}') == revision
            picked_selection = get('%val{selections_desc} %val{selection_desc}')
            keys(b'i')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'true')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('2 / 2'))
            assert get('%opt{fuzzy_picker_query}') == '#picked_'
            assert get('%opt{fuzzy_picker_revision}') == revision
            assert get('%val{selections_desc} %val{selection_desc}') == picked_selection
            assert '2.1,2.' in get('%opt{fuzzy_picker_active_row}')
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            keys(b'\x1b')
            wait_for(lambda: get('%val{buffile}') == str(source))
            assert get('%val{selections_desc} %val{selection_desc}') == original
            print('PASS: fuzzy default, Ctrl+n/p, Escape freezes, i resumes, cancel restores selections')

            keys(b':fuzzy-picker files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*fuzzy-picker-'))
            filtered(b'picked_', 2)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            keys(b'j')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            send('evaluate-commands -draft %{ execute-keys x; set-option buffer fuzzy_picker_target %val{selection} }')
            chosen = json.loads('"' + get('%opt{fuzzy_picker_target}') + '"')
            keys(b'i')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('2 / 2'))
            keys(b'\r')
            wait_for(lambda: get('%val{buffile}') == str(project / chosen))
            send('edit ' + quote(source))

            keys(b':fuzzy-picker files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*fuzzy-picker-'))
            filtered(b'picked_', 2)
            keys(b'\x0e')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            filtered(b'one', 1)
            assert get('%val{cursor_line}') == '1'
            assert '1.1,1.' in get('%opt{fuzzy_picker_active_row}')
            keys(b'\r')
            wait_for(lambda: get('%val{buffile}') == str(files[0]))
            send('edit ' + quote(source))
            print('PASS: Enter opens the preserved selection; a query edit selects its first match')

            keys(b':fuzzy-picker files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*fuzzy-picker-'))
            filtered(b'picked_', 2)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            send('select 2.1,2.1 1.1,1.1')
            send('evaluate-commands -draft %{ execute-keys x; set-option buffer fuzzy_picker_target %val{selection} }')
            main = json.loads('"' + get('%opt{fuzzy_picker_target}') + '"')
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
            send('fuzzy-picker files')
            wait_for(lambda: get('%val{bufname}').startswith('*fuzzy-picker-'))
            filtered(b'vanishing-', 2)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            first, second = map(Path, result_paths())
            second.unlink()
            picker_name = get('%val{bufname}')
            send('select 2.1,2.1 1.1,1.1; fuzzy-picker-accept')
            wait_for(lambda: first.name in get('%val{buflist}'))
            wait_for(lambda: b'No such file' in output or b'file not found' in output.lower())
            assert get('%val{bufname}') == picker_name
            send('select 1.1,1.1; fuzzy-picker-accept')
            wait_for(lambda: get('%val{buffile}') == str(first))
            first.unlink()
            print('PASS: a missing file reports the error in the picker and allows retry')

            bad = os.fsencode(project) + b"/invalid-\xff.txt"
            with open(bad, 'wb') as stream:
                stream.write(b'fixture')
            keys(b':fuzzy-picker files\r')
            wait_for(lambda: 'filename is not valid UTF-8' in get('%opt{fuzzy_picker_status}'))
            wait_for(lambda: b'File picker failed' in output)
            assert r'\xff' in get('%opt{fuzzy_picker_status}')
            assert get('%opt{fuzzy_picker_rows}') == '0'
            keys(b'picked_')
            wait_for(lambda: get('%opt{fuzzy_picker_query}') == '#picked_')
            assert 'File listing failed' in get('%opt{fuzzy_picker_status}')
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            assert 'File listing failed' in get('%opt{fuzzy_picker_status}')
            keys(b'\x1b')
            wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))
            os.unlink(bad)
            print('PASS: invalid UTF-8 fails the entire listing visibly and stays failed while filtering')

            send(f'buffer {quote(source)}')
            send('define-command -params 1.. fuzzy-picker-user-snapshot %{ snapshot-picker-args %arg{@} }')
            definition = root / 'workspace-picker.json'
            visits = root / 'visits.jsonl'
            append = ('import json, sys; from pathlib import Path; '
                      'Path(sys.argv[1]).open("a").write(json.dumps(sys.argv[2:]) + chr(10))')
            send(f'define-command -params 2 record-visit %{{ evaluate-commands %sh{{ '
                 f'python3 -c {shlex.quote(append)} {shlex.quote(str(visits))} "$@" }} }}')
            open_action = dict(command='edit', args=['-existing', '--', '{path}'])
            record_action = dict(command='record-visit', args=['one fixed arg', '{selection}'])
            spec = dict(source='files', preview='file', preview_on_start=True, matching='text',
                        label='Workspace', item='Path',
                        actions={'report': {'command': 'fuzzy-picker-user-snapshot'},
                                 'visit': open_action, 'record': record_action},
                        default='report')
            definition.write_text(json.dumps(spec))
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            filtered(b'picked_', 2)
            assert get('%opt{fuzzy_picker_title}') == 'Workspace> '
            args_file.unlink(missing_ok=True)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            send('execute-keys -with-maps P')
            wait_for(lambda: int(get('%opt{fuzzy_picker_gap_size}')) > 0)
            after = int(get('%opt{fuzzy_picker_gap_after}'))
            send(f'select {after + 1}.1,{after + 1}.1')
            send('fuzzy-picker-action report')
            time.sleep(0.2)
            assert not args_file.exists()
            assert get('%val{bufname}').startswith('*fuzzy-picker-')
            send('execute-keys -with-maps P')
            wait_for(lambda: get('%opt{fuzzy_picker_gap_size}') == '0')
            send('select 1.1,1.1 2.1,2.1')
            send('fuzzy-picker-action report')
            wait_for(args_file.exists)
            assert sorted(json.loads(args_file.read_text())) == sorted(map(str, files))
            wait_for(lambda: get('%val{buffile}') == str(source))
            args_file.unlink()
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            filtered(b'picked_', 2)
            keys(b'\r')  # Enter from the prompt uses the definition's default.
            wait_for(args_file.exists)
            assert json.loads(args_file.read_text())[0] in set(map(str, files))
            wait_for(lambda: get('%val{buffile}') == str(source))
            args_file.unlink()
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            filtered(b'no-such-test-filename', 0)
            keys(b'\r')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            assert not args_file.exists()
            assert get('%val{bufname}').startswith('*fuzzy-picker-')
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            filtered(b'picked_', 2)
            paths = result_paths()
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            send('select 1.2,1.2 2.2,2.2; fuzzy-picker-action record')
            wait_for(lambda: get('%val{buffile}') == str(source))
            assert [json.loads(line) for line in visits.read_text().splitlines()] == [
                ['one fixed arg', paths[1]], ['one fixed arg', paths[0]]]
            assert not get('%val{bufname}').startswith('*fuzzy-picker-')
            print('PASS: one declarative command per selected path, with exact arguments and main result last')
            field_action = dict(command='record-visit', args=['{name}', '{parent}'])
            fields_spec = dict(spec, display='{name}', match_on='{relative_path}',
                               actions={'record': field_action}, default='record')
            definition.write_text(json.dumps(fields_spec))
            visits.unlink()
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            filtered(b'sub/origin', 1)
            assert result_paths() == [str(source)]
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            send('evaluate-commands -draft %{ execute-keys x; set-option buffer fuzzy_picker_target %val{selection} }')
            assert get('%opt{fuzzy_picker_target}') == source.name
            send('fuzzy-picker-action record')
            wait_for(lambda: get('%val{buffile}') == str(source))
            assert json.loads(visits.read_text()) == [source.name, str(source.parent)]
            definition.write_text(json.dumps(dict(fields_spec, match_on='{bogus}')))
            error.unlink(missing_ok=True)
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            wait_for(error.exists)
            assert 'match_on must reference a field' in error.read_text()
            error.unlink()
            print('PASS: a file source can match its relative path, display its basename, and pass its name and parent separately')
            trailing = project / 'picked_trailing-\r\n\n'
            trailing.write_text('TRAILING_NEWLINE\n')
            backup_script = root / "backup ' once.kak"
            backup_script.write_text(r"""evaluate-commands %sh{
                file=$1
                cp -- "$file" "$file.bak" ||
                    printf '%s\n' "fail 'Copy failed'"
            }""")
            backup_action = dict(command='source', args=[str(backup_script), '{path}'])
            assert not any(Path(str(path) + '.bak').exists() for path in [*files, trailing])
            definition.write_text(json.dumps(dict(spec, actions={
                'backup': backup_action, 'visit': open_action}, default='visit')))
            send('set-register z original-register')
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            filtered(b'picked_', 3)
            paths = result_paths()
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            rows = [paths.index(str(path)) + 1 for path in (files[1], trailing)]
            send('select ' + ' '.join(f'{row}.2,{row}.2' for row in rows))
            send('fuzzy-picker-action backup')
            wait_for(lambda: get('%val{buffile}') == str(source))
            for path in (files[1], trailing):
                copy = Path(str(path) + '.bak')
                assert copy.read_bytes() == path.read_bytes()
                copy.unlink()
            assert not Path(str(files[0]) + '.bak').exists()
            assert get('%reg{z}') == 'original-register'
            assert '-selections' not in get('%val{buflist}')
            trailing.unlink()
            send('define-command fuzzy-picker-user-reject %{ snapshot-picker-args %val{selection}; fail "selection action rejected" }')
            definition.write_text(json.dumps(dict(spec, actions={
                'reject': dict(command='fuzzy-picker-user-reject', input='selections')},
                default='reject')))
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            filtered(b'picked_', 2)
            keys(b'\x1b')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            picker_name = get('%val{bufname}')
            selections = get('%val{selections_desc}')
            main_path = result_paths()[0]
            args_file.unlink()
            send('fuzzy-picker-action reject')
            wait_for(lambda: b'selection action rejected' in output)
            assert json.loads(args_file.read_text()) == [main_path]
            args_file.unlink()
            assert get('%val{bufname}') == picker_name
            assert get('%val{selections_desc}') == selections
            assert get('%reg{z}') == 'original-register'
            assert '-selections' not in get('%val{buflist}')
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            print('PASS: source gets one exact filename and backs up only selected rows; failed actions keep selections')

            invalid = dict(spec, actions={'report': {'command': 'echo injected'}})
            definition.write_text(json.dumps(invalid))
            error.unlink(missing_ok=True)
            send(f'fuzzy-picker {quote(definition)} {quote(project)}')
            wait_for(error.exists)
            assert 'without arguments' in error.read_text()
            error.unlink()
            print('PASS: explicit definition, custom default and named actions, exact selected values, and safe invalid/preview-only rows')


            keys(b':fuzzy-picker files\r')
            wait_for(lambda: get('%val{bufname}').startswith('*fuzzy-picker-'))
            socket_path = Path(get('%opt{fuzzy_picker_socket}'))
            send('execute-keys <esc>; quit!')
            wait_for(lambda: not socket_path.exists())
            assert '*fuzzy-picker-' not in get('%val{buflist}', 'observer')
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
