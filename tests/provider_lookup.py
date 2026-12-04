"""Names resolve from XDG configuration, never from the browsed project."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'libexec'))
from definitions import provider_names, provider_path


def define(root, name):
    path = root / 'kfp' / 'providers' / (name + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path


with TemporaryDirectory() as tmp:
    root = Path(tmp)
    user, first, second = (root / part for part in ('user', 'first', 'second'))
    user_files = define(user, 'files')
    first_files = define(first, 'files')
    second_files = define(second, 'files')
    define(first, 'ripgrep')
    define(second, 'ripgrep')
    define(first, 'not a name')
    (first_files.parent / 'directory.json').mkdir()
    fallbacks = os.pathsep.join(('', 'relative', str(first), str(second)))
    with patch.dict(os.environ, {'HOME': str(root), 'XDG_CONFIG_HOME': str(user),
                                 'XDG_CONFIG_DIRS': fallbacks}):
        assert provider_path('files') == user_files
        assert provider_names() == ['buffers', 'files', 'ripgrep']
        assert provider_path(str(second_files)) == second_files
        user_files.unlink()
        assert provider_path('files') == first_files
        first_files.unlink()
        assert provider_path('files') == second_files
        second_files.unlink()
        assert provider_path('files').parent.name == 'providers'
        user_files.symlink_to(root / 'missing-managed-file')
        assert provider_path('files') == user_files

    fallback = define(root / '.config', 'personal')
    project = root / 'project'
    define(project, 'outside')
    cwd = Path.cwd()
    try:
        os.chdir(project)
        with patch.dict(os.environ, {'HOME': str(root), 'XDG_CONFIG_HOME': '.',
                                     'XDG_CONFIG_DIRS': os.pathsep.join(('', '.', 'relative'))}):
            assert provider_path('personal') == fallback
            assert provider_names() == ['buffers', 'files', 'personal']
            for name in ('outside', '../outside', 'kfp/providers/outside.json'):
                try:
                    provider_path(name)
                except RuntimeError:
                    pass
                else:
                    raise AssertionError(f'Unexpected project-relative lookup: {name}')
    finally:
        os.chdir(cwd)

print('PASS: XDG provider precedence, explicit paths, fallback, and no project lookup')
