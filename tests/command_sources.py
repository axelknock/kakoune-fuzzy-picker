"""Exercise the installed picker with an external commit producer."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import uuid

from support import quote, wait_for


def run(kak, kakrc):
    example = Path(__file__).resolve().parents[1] / 'examples/commits'
    with tempfile.TemporaryDirectory(prefix='picker-command-source-') as directory:
        root = Path(directory)
        project = root / 'project'
        project.mkdir()
        (root / 'kak').mkdir()
        (root / 'kak/kakrc').symlink_to(kakrc)
        env = dict(os.environ, XDG_CONFIG_HOME=str(root))

        def git(*args):
            return subprocess.check_output(['git', *args], cwd=project, env=env, text=True).strip()

        git('init', '-q')
        git('config', 'user.name', 'Picker Test')
        git('config', 'user.email', 'picker@example.test')
        git('checkout', '-q', '-b', 'main')
        git('commit', '-q', '--allow-empty', '-m', 'first root commit')
        first = git('rev-parse', 'HEAD')
        git('commit', '-q', '--allow-empty', '-m', "second 'quoted' subject", '-m', 'Body β marker')
        second = git('rev-parse', 'HEAD')
        git('checkout', '-q', '-b', 'topic', first)
        (project / 'merged.txt').write_text('FIRST_PARENT_DIFF_MARKER\n')
        git('add', 'merged.txt')
        git('commit', '-q', '-m', 'topic changes')
        git('checkout', '-q', 'main')
        git('merge', '-q', '--no-ff', '-m', 'clean merge', '-m', 'MERGE_DESCRIPTION', 'topic')
        merge = git('rev-parse', 'HEAD')
        provider = json.loads((example / 'provider.json').read_text())
        provider['source']['command'] = [sys.executable, str(example / 'commits.py')]
        config = root / 'commits.json'
        config.write_text(json.dumps(provider))
        providers = root / 'kfp' / 'providers'
        providers.mkdir(parents=True)
        # Home Manager links individual files, leaving room for manual siblings.
        (providers / 'managed-commits.json').symlink_to(config)
        manual = providers / 'handwritten.json'
        session = 'command-picker-' + uuid.uuid4().hex[:10]
        ready, result = (root / name for name in ('ready', 'result'))
        process = subprocess.Popen(
            [kak, '-ui', 'json', '-s', session, '-e',
             f'rename-client picker; echo -to-file {quote(ready)} ready'],
            cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        )
        notices = []
        draw = None

        def read():
            nonlocal draw
            for line in process.stdout:
                event = json.loads(line)
                if event['method'] == 'info_show':
                    notices.append(json.dumps(event, ensure_ascii=False))
                if event['method'] == 'draw':
                    draw = json.dumps(event, ensure_ascii=False)

        threading.Thread(target=read, daemon=True).start()

        def send(command):
            subprocess.run([kak, '-p', session],
                           input=f'evaluate-commands -client picker {quote(command)}\n',
                           env=env, text=True, check=True, timeout=5)

        def get(expression):
            result.unlink(missing_ok=True)
            send(f'echo -to-file {quote(result)} -- {expression}')
            wait_for(result.exists)
            return result.read_text().strip()

        def keys(value):
            send(f'execute-keys -with-maps -with-hooks {quote(value)}')

        try:
            wait_for(ready.exists)
            process.stdin.write(json.dumps(dict(jsonrpc='2.0', method='resize', params=[32, 160])) + '\n')
            process.stdin.flush()
            send(f'fuzzy-picker managed-commits {quote(project)}')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('4 / 4'))
            assert get('%opt{fuzzy_picker_results}').split()[0] == merge
            keys('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            keys('p')
            wait_for(lambda: draw and 'MERGE_DESCRIPTION' in draw and 'FIRST_PARENT_DIFF_MARKER' in draw)
            keys('p')
            keys('i')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'true')
            keys('quoted')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            assert get('%opt{fuzzy_picker_results}') == second
            keys('<ret>')
            try:
                wait_for(lambda: any('Body β marker' in message and second in message
                                     for message in notices))
            except AssertionError as error:
                raise AssertionError((notices, get('%val{bufname}'))) from error
            wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))

            # A computed action must leave the editor responsive and must not
            # dispatch an old selection after the editor has moved on.
            started, release = root / 'started', root / 'release'
            provider['computed']['slow'] = {'argv': [
                sys.executable, '-c',
                'import pathlib,sys,time; start,release=map(pathlib.Path,sys.argv[1:3]); '
                'start.touch(); '
                'exec("while not release.exists(): time.sleep(.01)"); '
                'print("ACTION_VALUE "+sys.argv[3])',
                str(started), str(release), '{commit}',
            ]}
            provider['actions']['slow'] = {'kakoune': ['info', '--', '{slow}']}
            config.write_text(json.dumps(provider))
            send(f'fuzzy-picker {quote(config)} {quote(project)}')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('4 / 4'))
            keys('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            send('select 1.1,1.1; fuzzy-picker-action slow')
            wait_for(started.exists)
            send('select 2.1,2.1')
            assert get('%val{cursor_line}') == '2'
            release.touch()
            wait_for(lambda: any('Picker selection changed' in message for message in notices))
            assert not any('ACTION_VALUE' in message for message in notices)
            assert get('%val{bufname}').startswith('*fuzzy-picker-')
            send('fuzzy-picker-action slow')
            wait_for(lambda: any('ACTION_VALUE' in message for message in notices))
            wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))

            # Native JSON arrays need no line-oriented adapter. Arguments are
            # literal even with shell syntax; output rows may carry extra fields.
            literal = "$(not-a-command) ' β"
            provider['source']['format'] = 'json'
            provider['source']['command'] = [
                sys.executable, '-c',
                'import json,sys; print(json.dumps([dict(id="a", commit=sys.argv[1], '
                'label="array row", message="", extra=2)]))',
                literal,
            ]
            manual.write_text(json.dumps(provider))
            send(f'fuzzy-picker handwritten {quote(project)}')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            assert get('%opt{fuzzy_picker_results}') == literal
            keys('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            keys('<esc>')
            wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))

            # A long label may come from any provider. Keep the full row
            # searchable without sending one replacement per hidden character.
            content = 'first 界 ' + 'x' * 350_000 + ' NEEDLE'
            target = root / 'long.txt'
            target.write_text('header\n' + content + '\n')
            data = root / 'long-result.json'
            column = len(content.removesuffix('NEEDLE').encode()) + 1
            data.write_text(json.dumps([dict(
                id='long', path=str(target), column=str(column),
                label=content, message='LONG_COMMAND_PREVIEW',
            )]))
            long_provider = root / 'long-provider.json'
            long_provider.write_text(json.dumps(dict(
                source=dict(command=['cat', str(data)], format='json',
                            fields=['path', 'column', 'label', 'message'], target='path'),
                matching='text', display='{label}', match_on='{label}',
                label='Lines', item='Line', preview_on_start=True,
                preview=dict(title='Long line', template='{message}'),
                actions=dict(open=dict(kakoune=['edit', '-existing', '--', '{path}', '2', '{column}'])),
                default='open',
            )))
            send(f'fuzzy-picker {quote(long_provider)}')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            keys('NEEDLE')
            wait_for(lambda: get('%opt{fuzzy_picker_query}') == '#NEEDLE')
            wait_for(lambda: draw and 'LONG_COMMAND_PREVIEW' in draw and '…' in draw)
            assert len(get('%opt{fuzzy_picker_preview_right}')) < 10_000
            assert get('%opt{fuzzy_picker_results}') == str(target)
            keys('<ret>')
            wait_for(lambda: get('%val{buffile}') == str(target))
            assert get('%val{cursor_line} %val{cursor_column}') == f'2 {column}'
            print('PASS: long command-provider rows stay responsive with exact byte-column actions')

            # A query-driven command receives one literal argument. The
            # fuzzy suffix never starts a replacement process.
            launches = root / 'launches'
            slow_pid = root / 'slow-pid'
            producer = root / 'producer.py'
            producer.write_text('''import json
import os
from pathlib import Path
import sys
import time

log, slow = map(Path, sys.argv[1:3])
query = sys.argv[3]
with log.open('a') as file:
    file.write(json.dumps(query) + '\\n')
if query == 'slow':
    slow.write_text(str(os.getpid()))
    time.sleep(30)
if query == 'bad':
    sys.exit('test query rejected')
for name in ('first', 'second'):
    print(json.dumps(dict(id=name, label=name, commit=query + ':' + name,
                          message='LIVEPREVIEW ' + query + ' ' + name)))
''')
            provider['source']['command'] = [
                sys.executable, str(producer), str(launches), str(slow_pid), '{query}',
            ]
            provider['source']['format'] = 'jsonl'
            provider['source']['debounce_ms'] = 250
            provider['preview'] = {'template': '{message}'}
            provider['preview_on_start'] = True
            config.write_text(json.dumps(provider))

            def launched():
                return [json.loads(line) for line in launches.read_text().splitlines()] if launches.exists() else []

            def query(value):
                send(f'fuzzy-picker-query {quote(value)}')

            send(f'fuzzy-picker {quote(config)}')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('0 / 0'))
            assert launched() == []
            query('superseded#')
            query('alpha#')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == 'alpha:first alpha:second')
            assert launched() == ['alpha']
            send('fuzzy-picker-step ,j')
            wait_for(lambda: draw and 'LIVEPREVIEW alpha second' in draw)
            query('beta#')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == 'beta:first beta:second')
            assert get('%val{cursor_line}') == '2'
            wait_for(lambda: draw and 'LIVEPREVIEW beta second' in draw)
            query('beta#second')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == 'beta:second')
            assert launched() == ['alpha', 'beta']
            query('slow#')
            wait_for(slow_pid.exists)
            query(r'^literal\#hash#second')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == '^literal#hash:second')
            assert launched() == ['alpha', 'beta', 'slow', '^literal#hash']
            try:
                os.kill(int(slow_pid.read_text()), 0)
            except ProcessLookupError:
                pass
            else:
                raise AssertionError('Superseded source process is still running')
            query('bad#')
            wait_for(lambda: 'test query rejected' in get('%opt{fuzzy_picker_status}'))
            assert get('%opt{fuzzy_picker_results}') == ''
            query('#first')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == ':first')
            query('#second')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == ':second')
            assert launched()[-2:] == ['bad', '']
            query('#')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('0 / 0'))
            assert launched()[-2:] == ['bad', '']
            keys('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            keys('<esc>')
            wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))
            provider['source']['fuzzy_prefilter'] = True
            config.write_text(json.dumps(provider))
            send(f'fuzzy-picker {quote(config)}')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('0 / 0'))
            query('#scd')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == 's.*c.*d:second')
            query('#fir')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == 'f.*i.*r:first')
            query('explicit#fir')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == 'explicit:first')
            query('explicit#scd')
            wait_for(lambda: get('%opt{fuzzy_picker_results}') == 'explicit:second')
            assert launched()[-3:] == ['s.*c.*d', 'f.*i.*r', 'explicit']
            keys('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            keys('<esc>')
            wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))
            provider['source'].pop('fuzzy_prefilter')
            provider['source'].pop('debounce_ms')
            provider['source']['format'] = 'json'
            provider['preview_on_start'] = False

            provider['source']['command'] = [
                sys.executable, '-c',
                'import json; print(json.dumps([dict(id="a", commit="x", label="x", message="")] * 2))',
            ]
            config.write_text(json.dumps(provider))
            send(f'fuzzy-picker {quote(config)}')
            wait_for(lambda: 'nonempty, unique id' in get('%opt{fuzzy_picker_status}'))
            assert get('%opt{fuzzy_picker_results}') == ''
        finally:
            try:
                send('kill!')
            except subprocess.SubprocessError:
                process.terminate()
            process.wait(timeout=5)
    print('PASS: command sources, debounce and cancellation, live preview, and recoverable errors')


if __name__ == '__main__':
    run(*sys.argv[1:])
