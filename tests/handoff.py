"""Drive scoped handoffs through native Kakoune selections."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from support import quote, wait_for


def run(kak, kakrc):
    with tempfile.TemporaryDirectory(prefix='picker-handoff-') as directory:
        root = Path(directory)
        (root / 'kak').mkdir()
        (root / 'kak/kakrc').symlink_to(kakrc)
        providers = root / 'kfp/providers'
        providers.mkdir(parents=True)
        env = dict(os.environ, XDG_CONFIG_HOME=str(root))
        project = root / 'project'
        project.mkdir()
        unusual = project / "-a 'quoted' β.txt"
        other = project / 'b.txt'
        excluded = project / 'not-selected.txt'
        for path in (unusual, other, excluded):
            path.write_text('needle\nneedle\n', encoding='utf-8')
        log = root / 'scope.json'
        script = root / 'search.py'
        script.write_text("""
import json
from pathlib import Path
import sys

pattern, scope_log = sys.argv[1:]
scope = sys.stdin.read()
Path(scope_log).write_text(scope)
paths = map(Path, json.loads(scope)) if scope else sorted(Path.cwd().glob('*.txt'))
for path in paths:
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if pattern in line:
            print(json.dumps(dict(id=f'{path}:{number}', path=str(path),
                                  line=str(number), text=f'{path.name} {line}')))
""")
        search = {
            'source': {'command': [sys.executable, str(script), '{query}', str(log)],
                       'fields': {'path': 'file-path', 'line': 'integer', 'text': 'text'}, 'target': 'path', 'debounce_ms': 0},
            'accepts': 'file-path', 'preview': 'none', 'display': '{text}', 'matching': 'text',
            'label': 'Search', 'item': 'Match', 'default': 'open',
            'actions': {'open': {'kakoune': ['edit', '-existing', '--', '{path}', '{line}']}},
        }
        (providers / 'search.json').write_text(json.dumps(search))
        (providers / 'commits.json').write_text(json.dumps(dict(search, accepts='commit-id')))
        # Ambiguous types must not silently choose one field or go unscoped.
        source = dict(search['source'])
        source['fields'] = dict(source['fields'], text='file-path')
        (providers / 'ambiguous.json').write_text(json.dumps(dict(search, source=source)))
        ready, result = root / 'ready', root / 'result'
        session = 'handoff-' + uuid.uuid4().hex[:10]
        process = subprocess.Popen(
            [kak, '-ui', 'json', '-s', session, '-e',
             f'rename-client picker; echo -to-file {quote(ready)} ready'],
            cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)

        notices = []

        def read():
            for line in process.stdout:
                event = json.loads(line)
                if event['method'] == 'info_show':
                    notices.append(event['params'])

        threading.Thread(target=read, daemon=True).start()

        def send(command):
            subprocess.run([kak, '-p', session], input=f'evaluate-commands -client picker {quote(command)}\n',
                           env=env, text=True, check=True, timeout=5)

        def get(expression):
            result.unlink(missing_ok=True)
            send(f'echo -to-file {quote(result)} -- {expression}')
            wait_for(result.exists)
            return result.read_text().strip()

        def expect_count(count):
            wait_for(lambda: get('%opt{fuzzy_picker_rows}') == str(count))

        def freeze():
            send("execute-keys -with-maps -with-hooks '<esc>'")
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')

        def pick(provider):
            send(f'fuzzy-picker {quote(provider)}')

        def mapped(key):
            send(f"execute-keys -with-maps -with-hooks '<space>{key}'")

        def search_for(term):
            send(f'fuzzy-picker-query {quote(term)}')

        try:
            wait_for(ready.exists)
            # One file-backed buffer; the scratch buffer deliberately has the
            # absolute name of a different file on disk.
            send(f'edit -- {quote(unusual)}')
            open_name = get('%val{bufname}')
            send(f'edit -scratch {quote(excluded)}')
            origin = get('%val{bufname}')
            send("map global user f ':fuzzy-picker files<ret>'")
            send("map global user / ':fuzzy-picker search<ret>'")
            send(f'fuzzy-picker search {quote(project)}')
            search_for('needle#')
            expect_count(6)
            assert log.read_text() == ''  # Plain starts get EOF, not a selection.
            freeze()
            parent = get('%val{bufname}')
            # Keep both lines from one file and one line from another.
            send('select 1.2,2.1 3.2,3.2')
            selection = get('%val{selections_desc}')
            mapped('f')
            wait_for(lambda: get('%val{bufname}') != parent)
            expect_count(2)
            assert get('%opt{fuzzy_picker_query}') == '#'
            assert str(unusual) in get('%opt{fuzzy_picker_results}')
            assert str(other) in get('%opt{fuzzy_picker_results}')
            assert str(excluded) not in get('%opt{fuzzy_picker_results}')
            freeze()
            files_buffer = get('%val{bufname}')
            send('select 1.2,1.2 2.2,2.2')
            mapped('/')
            wait_for(lambda: get('%val{bufname}') != files_buffer)
            search_for('needle#')
            expect_count(4)
            assert set(json.loads(log.read_text())) == {str(unusual), str(other)}
            # Let the liveness timer run while two ancestor pickers are hidden.
            time.sleep(2.2)
            freeze()
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == files_buffer)
            pick('commits')
            wait_for(lambda: any('do not provide' in str(notice) for notice in notices))
            assert get('%val{bufname}') == files_buffer
            send('select 1.2,1.2 2.2,2.2')
            pick('buffers')
            wait_for(lambda: get('%val{bufname}') != files_buffer)
            expect_count(1)
            assert get('%opt{fuzzy_picker_results}') == open_name
            freeze()
            buffers_buffer = get('%val{bufname}')
            mapped('f')
            wait_for(lambda: get('%val{bufname}') != buffers_buffer)
            expect_count(1)
            assert get('%opt{fuzzy_picker_results}') == str(unusual)
            freeze()
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == buffers_buffer)
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == files_buffer)
            assert get('%opt{fuzzy_picker_rows}') == '2'
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == parent)
            assert get('%val{selections_desc}') == selection
            assert get('%opt{fuzzy_picker_query}') == 'needle#'
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == origin)
            send(f'fuzzy-picker ambiguous {quote(project)}')
            search_for('needle#')
            expect_count(6)
            freeze()
            ambiguous = get('%val{bufname}')
            mapped('f')
            wait_for(lambda: any('multiple' in str(notice) for notice in notices))
            assert get('%val{bufname}') == ambiguous
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == origin)
            pick('buffers')
            search_for('quoted|not-selected#')
            expect_count(2)
            freeze()
            buffers_buffer = get('%val{bufname}')
            send('select 1.1,1.1 2.1,2.1')
            selection = get('%val{selections_desc}')
            mapped('f')
            wait_for(lambda: any("empty 'path'" in str(notice) and excluded.name in str(notice)
                                 for notice in notices))
            assert get('%val{bufname}') == buffers_buffer
            assert get('%val{selections_desc}') == selection
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == origin)
            send(f'fuzzy-picker files {quote(project)}')
            expect_count(3)
            freeze()
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{bufname}') == origin)
        except Exception:
            print(notices, file=sys.stderr)
            print(get('%val{bufname} %opt{fuzzy_picker_status} %opt{fuzzy_picker_filtering} %val{selections_desc}'), file=sys.stderr)
            raise
        finally:
            try:
                send('kill!')
            finally:
                process.wait(timeout=5)
    print('PASS: bidirectional scoped picker handoffs, exact selections, deduplication, nesting, and cancel')


if __name__ == '__main__':
    run(*sys.argv[1:])
