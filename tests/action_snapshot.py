"""Actions may use only the successful snapshot for the current query and data."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'libexec'))
from main import Picker
from query import source_query


def run():
    picker = Picker.__new__(Picker)
    picker.query = '#readme'
    picker.source_pending = False
    picker.source_error = None
    picker.dataset_revision = 2
    picker.snapshots = {'4': dict(query='#readme', valid=True, dataset_revision=2)}
    event = dict(revision='4', query='#readme')
    assert picker.current_results(event)
    assert not picker.current_results(dict(event, revision='3'))
    assert not picker.current_results(dict(event, query='#notes'))
    picker.query = 'notes'
    assert not picker.current_results(event)
    picker.query = '#readme'
    picker.dataset_revision = 3
    assert not picker.current_results(event)
    picker.dataset_revision = 2
    picker.source_pending = True
    assert not picker.current_results(event)
    picker.source_pending = False
    picker.source_error = 'Invalid regex'
    assert not picker.current_results(event)
    picker.source_error = None
    picker.snapshots['4']['valid'] = False
    assert not picker.current_results(event)
    assert source_query('#   ', fuzzy_prefilter=True)[0] is None
    assert source_query('#dck') == ('', 'dck')
    assert source_query('#dck', fuzzy_prefilter=True) == ('d.*c.*k', 'dck')
    assert source_query('dck', fuzzy_prefilter=True) == ('d.*c.*k', 'dck')
    assert source_query('docker#dck', fuzzy_prefilter=True) == ('docker', 'dck')
    assert source_query('#a !other ^longer$', fuzzy_prefilter=True)[0] == 'l.*o.*n.*g.*e.*r'
    assert source_query(r'#c++', fuzzy_prefilter=True)[0] == r'c.*\+.*\+'
    assert source_query('#!ignored', fuzzy_prefilter=True)[0] == ''
    print('PASS: picker actions require the current valid result snapshot')


if __name__ == '__main__':
    run()
