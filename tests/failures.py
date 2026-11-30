"""Exercise a damaged plain installation through the editor command."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

from support import quote, wait_for


def run(kak, plugin):
    with tempfile.TemporaryDirectory(prefix='picker-failures-') as temp:
        root = Path(temp)
        project = root / 'project'
        project.mkdir()
        (project / 'canary.txt').touch()
        installed = root / 'plugin'
        shutil.copytree(Path(plugin).parent, installed)
        matcher = installed / 'libexec/nucleo-helper-util'
        matcher.unlink()
        config = root / 'config/kak'
        config.mkdir(parents=True)
        (config / 'kakrc').write_text('source ' + quote(installed / 'native-picker.kak'))
        ready, error, status = (root / f for f in ('ready', 'error', 'status'))
        env = dict(os.environ, XDG_CONFIG_HOME=str(config.parent))
        session = 'picker-failure-' + uuid.uuid4().hex[:10]
        process = subprocess.Popen([kak, '-ui', 'dummy', '-s', session, '-e',
                                    f'rename-client fixture; echo -to-file {quote(ready)} ready'],
                                   cwd=project, env=env, stdin=subprocess.PIPE)

        def send(command):
            subprocess.run([kak, '-p', session], input=f'evaluate-commands -client fixture {quote(command)}\n',
                           text=True, env=env, timeout=5, check=True)

        try:
            wait_for(ready.exists)
            send(f'try %{{ native-picker-files }} catch %{{ echo -to-file {quote(error)} -- %val{{error}} }}')
            wait_for(error.exists)
            assert 'matcher is missing' in error.read_text()

            matcher.write_text('#!/bin/sh\nexit 7\n')
            matcher.chmod(0o755)
            send('native-picker-files')

            def failed():
                status.unlink(missing_ok=True)
                send(f'echo -to-file {quote(status)} -- %opt{{native_picker_status}} %opt{{native_picker_rows}}')
                wait_for(status.exists)
                message = status.read_text().strip()
                return message.startswith('Matcher ') and message.endswith(' 0')

            wait_for(failed)
            send('execute-keys <esc>; native-picker-cancel')
            print('PASS: missing and unexpectedly exiting matcher are reported by the editor')
        finally:
            subprocess.run([kak, '-p', session], env=env, input='kill!\n', text=True, timeout=5)
            process.wait(timeout=5)


if __name__ == '__main__':
    run(*sys.argv[1:])
