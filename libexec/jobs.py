"""Schedule the latest request for one independently cancellable job."""

import threading
import time

from command_runner import CommandCancelled


class LatestJob:
    """One cancellable running job and one replaceable pending request."""

    def __init__(self, notify):
        self.notify = notify
        self.generation = 0
        self.pending = None
        self.running = None

    def reset(self):
        self.generation += 1
        self.pending = None
        if self.running:
            self.running[0].set()

    def queue(self, delay, resolve):
        self.pending = (self.generation, time.monotonic() + delay, resolve)

    def tick(self):
        if self.running:
            if self.running[1].is_alive():
                return
            self.running = None
        if self.pending is None or time.monotonic() < self.pending[1]:
            return
        ident, _, resolve = self.pending
        self.pending = None
        cancel = threading.Event()

        def run():
            try:
                values = resolve(cancel)
            except CommandCancelled:
                return
            self.notify((ident, values))

        thread = threading.Thread(target=run, daemon=True)
        self.running = (cancel, thread)
        thread.start()

    def close(self):
        self.reset()
        if self.running:
            self.running[1].join(timeout=1)
