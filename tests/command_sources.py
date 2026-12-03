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
            send(f'native-picker managed-commits {quote(project)}')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('4 / 4'))
            assert get('%opt{native_picker_results}').split()[0] == merge
            keys('<esc>')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys('p')
            wait_for(lambda: draw and 'MERGE_DESCRIPTION' in draw and 'FIRST_PARENT_DIFF_MARKER' in draw)
            keys('p')
            keys('i')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'true')
            keys('quoted')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            assert get('%opt{native_picker_results}') == second
            keys('<ret>')
            try:
                wait_for(lambda: any('Body β marker' in message and second in message
                                     for message in notices))
            except AssertionError as error:
                raise AssertionError((notices, get('%val{bufname}'))) from error
            wait_for(lambda: not get('%val{bufname}').startswith('*native-picker-'))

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
            send(f'native-picker {quote(config)} {quote(project)}')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('4 / 4'))
            keys('<esc>')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            send('select 1.1,1.1; native-picker-action slow')
            wait_for(started.exists)
            send('select 2.1,2.1')
            assert get('%val{cursor_line}') == '2'
            release.touch()
            wait_for(lambda: any('Picker selection changed' in message for message in notices))
            assert not any('ACTION_VALUE' in message for message in notices)
            assert get('%val{bufname}').startswith('*native-picker-')
            send('native-picker-action slow')
            wait_for(lambda: any('ACTION_VALUE' in message for message in notices))
            wait_for(lambda: not get('%val{bufname}').startswith('*native-picker-'))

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
            send(f'native-picker handwritten {quote(project)}')
            wait_for(lambda: get('%opt{native_picker_status}').startswith('1 / 1'))
            assert get('%opt{native_picker_results}') == literal
            keys('<esc>')
            wait_for(lambda: get('%opt{native_picker_filtering}') == 'false')
            keys('<esc>')
            wait_for(lambda: not get('%val{bufname}').startswith('*native-picker-'))

            provider['source']['command'] = [
                sys.executable, '-c',
                'import json; print(json.dumps([dict(id="a", commit="x", label="x", message="")] * 2))',
            ]
            config.write_text(json.dumps(provider))
            send(f'native-picker {quote(config)}')
            wait_for(lambda: 'nonempty, unique id' in get('%opt{native_picker_status}'))
            assert get('%opt{native_picker_results}') == ''
        finally:
            try:
                send('kill!')
            except subprocess.SubprocessError:
                process.terminate()
            process.wait(timeout=5)
    print('command sources: commit filtering and action, JSON arrays, literal argv, duplicate IDs')


if __name__ == '__main__':
    run(*sys.argv[1:])
