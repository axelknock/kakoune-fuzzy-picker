import time


def quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def wait_for(predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError('Timed out waiting for Kakoune')
