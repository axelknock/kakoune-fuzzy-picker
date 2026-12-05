from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'libexec'))
from records import handoff_values


def entry(value):
    return {'id': 'example', 'fields': {'input': value}}


assert handoff_values(list(map(entry, ('b', 'a', 'b', ' ', '0'))),
                      'commit-id', 'input', None) == ['b', 'a', ' ', '0']

for invalid in (entry(''), {'id': 'missing', 'fields': {}}):
    try:
        handoff_values([entry('present'), invalid], 'commit-id', 'input', None)
    except RuntimeError as error:
        assert "empty 'input'" in str(error)
    else:
        raise AssertionError('A mixed valid/empty selection should be rejected')

with TemporaryDirectory() as directory:
    root = Path(directory)
    (root / 'target').touch()
    (root / 'alias').symlink_to('target')
    assert handoff_values(list(map(entry, ('./target', str(root / 'alias'), 'target'))),
                          'file-path', 'input', directory) == [str((root / 'target').resolve())]

print('PASS: typed handoff validates every value and deduplicates resolved paths and generic inputs')
