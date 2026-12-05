"""Run the editor fixtures with private configuration and session sockets."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from support import quote


def run(kak, plugin):
    tests = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='kak-fuzzy-picker-tests-') as temp:
        root = Path(temp)
        rc = root / 'fixture.kak'
        rc.write_text('' if plugin == '--autoload' else 'source ' + quote(Path(plugin).resolve()))
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        for key in ('HOME', 'XDG_RUNTIME_DIR', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_CONFIG_HOME',
                    'XDG_DATA_HOME', 'TMPDIR'):
            path = root / key.lower()
            path.mkdir(mode=0o700)
            env[key] = str(path)
        for test in ('action_snapshot.py', 'handoff_values.py', 'highlights.py', 'lazy_previews.py', 'provider_lookup.py'):
            subprocess.run([sys.executable, '-B', tests / test], env=env, check=True)
        for test in ('pickers.py', 'previews.py', 'buffers.py', 'command_sources.py', 'handoff.py'):
            subprocess.run([sys.executable, '-B', tests / test, kak, rc], env=env, check=True)
        if plugin != '--autoload':
            subprocess.run([sys.executable, '-B', tests / 'failures.py', kak, Path(plugin).resolve()],
                           env=env, check=True)


if __name__ == '__main__':
    run(*sys.argv[1:])
