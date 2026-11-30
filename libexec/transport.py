"""Shared transport for native pickers routed to a Kakoune client."""

import subprocess
import time

KAK = 'kak'


def quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def call(state, commands, directory):
    done, error = directory / 'done', directory / 'error'
    command = f"evaluate-commands -client {quote(state['client'])} -- {quote(commands)}"
    script = (f"try {quote(command)} catch "
              f"{quote(f'echo -to-file {quote(error)} -- %val{{error}}')}; "
              f"echo -to-file {quote(done)} done")
    subprocess.run([KAK, '-p', state['session']], check=True, text=True,
                   timeout=2, input=script + '\n')
    deadline = time.monotonic() + 5
    while not done.exists():
        if time.monotonic() > deadline:
            raise RuntimeError('Kakoune did not answer the picker request')
        time.sleep(0.01)
    if error.exists():
        raise RuntimeError(error.read_text().strip())
