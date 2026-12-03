"""Emit JSON Lines for commits reachable from HEAD."""

import json
import subprocess

result = subprocess.run(
    ['git', '--no-pager', 'log', '-n', '500', '-z', '--encoding=UTF-8', '--no-show-signature', '--no-notes', '--no-color',
     '--format=%H%x00%h%x00%s%x00%b', 'HEAD', '--'],
    stdout=subprocess.PIPE,
)
result.check_returncode()
fields = result.stdout.decode('utf-8', errors='replace').split('\0')
for commit, short, subject, body in zip(fields[::4], fields[1::4], fields[2::4], fields[3::4]):
    print(json.dumps(dict(id=commit, commit=commit, label=f'{short}  {subject}',
                          message=f'{commit}\n\n{subject}\n\n{body}'.rstrip())))
