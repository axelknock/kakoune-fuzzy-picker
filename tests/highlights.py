"""Highlights follow the display bytes even when a raw candidate is escaped."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'libexec'))
from main import displayed_ranges
from providers import display


def check(raw, ranges, expected):
    assert list(displayed_ranges(dict(match_text=raw, text=display(raw)), ranges)) == expected


if __name__ == '__main__':
    check('aβz', [(1, 3)], [(2, 2)])
    check('aβ\tz', [(1, 4), (4, 5)], [(2, 5), (6, 6)])
    check('a"\\z', [(1, 3)], [(2, 5)])
    check('a\x01z', [(1, 2)], [(2, 7)])
    print('PASS: raw Unicode highlight offsets map to escaped display columns')
