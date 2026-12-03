"""Exercise the open-buffer provider through a private Kakoune JSON UI."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
import uuid

from support import quote, wait_for


def run(kak, kakrc):
    with tempfile.TemporaryDirectory(prefix='picker-buffers-') as directory:
        root = Path(directory).resolve()
        (root / 'kak').mkdir()
        (root / 'kak/kakrc').symlink_to(kakrc)
        source = root / 'origin file.rs'
        source.write_text('ON_DISK\n')
        (root / 'unopened.txt').touch()
        scratch = "*notes 'ß\r\n\t\x01 scratch*"
        hidden = '*picker fixture*'
        session = 'buffer-picker-' + uuid.uuid4().hex[:10]
        env = dict(os.environ, XDG_CONFIG_HOME=str(root))
        ready, result, args = (root / name for name in ('ready', 'result', 'args.json'))
        init = f'rename-client picker; edit {quote(source)}; echo -to-file {quote(ready)} ready'
        process = subprocess.Popen([kak, '-ui', 'json', '-s', session, '-e', init],
                                   cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        draws = []
        notices = []

        def read():
            for line in process.stdout:
                event = json.loads(line)
                if event['method'] == 'draw':
                    draws.append(event)
                elif event['method'] == 'info_show':
                    notices.append(json.dumps(event, ensure_ascii=False))

        threading.Thread(target=read, daemon=True).start()

        def send(command):
            subprocess.run([kak, '-p', session], input=f'evaluate-commands -client picker {quote(command)}\n',
                           text=True, check=True, timeout=5)

        def get(value):
            result.unlink(missing_ok=True)
            send(f'echo -to-file {quote(result)} -- {value}')
            wait_for(result.exists)
            return result.read_bytes().decode().rstrip('\n')

        def keys(value):
            send(f'execute-keys -with-maps -with-hooks {quote(value)}')

        def visible():
            return json.dumps(draws[-1], ensure_ascii=False) if draws else ''

        def targets():
            args.unlink(missing_ok=True)
            send('capture-buffer-results %opt{native_picker_results}')
            wait_for(args.exists)
            return json.loads(args.read_text())

        try:
            wait_for(ready.exists)
            origin = get('%val{bufname}')
            process.stdin.write(json.dumps(dict(jsonrpc='2.0', method='resize', params=[30, 130])) + '\n')
            process.stdin.flush()
            dump = ('import json, sys; from pathlib import Path; '
                    'p = Path(sys.argv[1]); q = p.with_suffix(".tmp"); '
                    'q.write_text(json.dumps(sys.argv[2:])); q.replace(p)')
            send(f'define-command -params 0.. capture-buffer-results %{{ evaluate-commands %sh{{ '
                 f'python3 -c {shlex.quote(dump)} {shlex.quote(str(args))} "$@" }} }}')
            send(f'execute-keys iUNSAVED_FILE_MARKER<esc>; '
                 f'edit -scratch {quote(scratch)}; execute-keys iSCRATCH_MARKER<esc>; '
                 f'edit -scratch {quote(hidden)}; set-option buffer filetype native-picker; buffer {quote(origin)}')
            send('native-picker-buffers')
            wait_for(lambda: origin in targets())
            all_names = targets()
            assert all_names[0] == origin, all_names
            assert scratch in all_names, all_names
            assert hidden not in all_names and not any('unopened.txt' in n for n in all_names)
            assert not any(n.startswith('*native-picker-kak-pick-') for n in all_names)
            assert get('%opt{native_picker_title}').startswith('Buffers>')
            assert get('%opt{native_picker_preview_command}') == 'nop'
            keys('notes')
            wait_for(lambda: targets() == [scratch])
            keys('<esc>')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys('p')
            wait_for(lambda: 'SCRATCH_MARKER' in visible())
            assert '┃' in visible()
            send('set-option buffer native_picker_preview_side left')
            keys('<c-l>')
            wait_for(lambda: '┃' in visible() and visible().index('Preview') < visible().index('┃'))
            before = get('%val{selections_desc}')
            keys('P')
            wait_for(lambda: int(get('%opt{native_picker_gap_size}')) > 0)
            wait_for(lambda: 'SCRATCH_MARKER' in visible())
            assert get('%val{selections_desc}') == before
            keys('<ret>')
            wait_for(lambda: get('%val{bufname}') == scratch)

            send('native-picker-buffers')
            wait_for(lambda: scratch in targets())
            keys('.rs')
            wait_for(lambda: targets() == [origin])
            keys('<esc>')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys('p')
            wait_for(lambda: 'UNSAVED_FILE_MARKER' in visible())
            keys('<ret>')
            wait_for(lambda: get('%val{bufname}') == origin)
            assert get('%val{modified}') == 'true'
            assert source.read_text() == 'ON_DISK\n'
            assert get('%val{buflist}').find('notes') >= 0
            comma = '*comma, scratch*'
            send(f'edit -scratch {quote(comma)}; buffer {quote(origin)}; native-picker-buffers')
            wait_for(lambda: comma in targets())
            keys('comma')
            wait_for(lambda: targets() == [comma])
            keys('<ret>')
            wait_for(lambda: get('%val{bufname}') == comma)
            send(f'buffer {quote(origin)}; delete-buffer -- {quote(comma)}')
            stale = '*vanishes-after-listing*'
            send(f'edit -scratch {quote(stale)}; buffer {quote(origin)}; native-picker-buffers')
            wait_for(lambda: stale in targets())
            keys('vanishes-after-listing')
            wait_for(lambda: targets() == [stale])
            keys('<esc>')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            send(f'delete-buffer -- {quote(stale)}')
            picker = get('%val{bufname}')
            keys('<ret>')
            wait_for(lambda: any('no such buffer' in message.lower() for message in notices))
            assert get('%val{bufname}') == picker
            keys('<esc>')
            wait_for(lambda: get('%val{bufname}') == origin)
            send('set-option buffer native_picker_preview_on_start true; native-picker-buffers')
            wait_for(lambda: origin in targets())
            wait_for(lambda: 'Preview' in visible() and 'UNSAVED_FILE_MARKER' in visible())
            assert get('%opt{native_picker_filtering}') == 'true'
            keys('<esc>')
            keys('p')
            wait_for(lambda: get('%opt{native_picker_preview_command}') == 'nop')
            wait_for(lambda: 'UNSAVED_FILE_MARKER' not in visible())
            send('native-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == origin)
            assert get('%opt{native_picker_preview_on_start}') == 'true'
            send('native-picker-buffers')
            wait_for(lambda: origin in targets())
            wait_for(lambda: 'Preview' in visible() and 'UNSAVED_FILE_MARKER' in visible())
            send('native-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == origin)
            definition = root / 'buffers.json'
            definition.write_text(json.dumps(dict(
                source='buffers', matching='text', preview='none', preview_on_start=True,
                label='Named Buffers', item='Buffer', default='switch',
                actions={'switch': 'switch-buffer', 'capture': {'command': 'native-picker-user-capture'}})))
            send('define-command -params 1.. native-picker-user-capture %{ capture-buffer-results %arg{@} }')
            send(f'native-picker {quote(definition)}')
            wait_for(lambda: scratch in targets())
            keys('notes')
            wait_for(lambda: targets() == [scratch])
            keys('<esc>')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys('p')
            assert get('%opt{native_picker_preview_command}') == 'nop'
            args.unlink(missing_ok=True)
            send('native-picker-action capture')
            wait_for(args.exists)
            assert json.loads(args.read_text()) == [scratch]
            wait_for(lambda: get('%val{bufname}') == origin)
            definition.write_text(json.dumps(dict(
                source='buffers', matching='text', preview='none',
                display='{name}', match_on='{filetype}',
                label='By Filetype', item='Buffer', default='switch',
                actions={'switch': {'command': 'buffer', 'args': ['--', '{name}']}})))
            send(f'buffer {quote(scratch)}; set-option buffer filetype test-record-kind; buffer {quote(origin)}')
            send(f'native-picker {quote(definition)}')
            wait_for(lambda: scratch in targets())
            keys('test-record-kind')
            wait_for(lambda: targets() == [scratch])
            keys('<ret>')
            wait_for(lambda: get('%val{bufname}') == scratch)
            print('PASS: a buffer source can match filetype and switch by its exact name')
            print('PASS: custom buffer definition, disabled preview, and exact named-action argument')
            print('PASS: buffer preview default from the opening buffer survives a per-instance toggle')
            print('PASS: open file and scratch buffers, exact names, switch, unsaved preview, and missing buffers')
        finally:
            subprocess.run([kak, '-p', session], input='kill!\n', text=True, check=False, timeout=5)
            process.wait(timeout=5)


if __name__ == '__main__':
    run(sys.argv[1], Path(sys.argv[2]))
