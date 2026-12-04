"""Send editor events without importing the picker controller and providers."""

import json
import socket
import sys


def event(args):
    path, client, action, epoch, query, revision, selections, line, window_range, height, width, preview_width, preview_height, preview_side, main, gap_after, gap_size, argument, *extra = args
    message = dict(client=client, action=action, argument=argument, directory=extra[0] if extra else "",
                   epoch=int(epoch), query=query,
                   revision=revision, selections=selections, main=main, gap_after=int(gap_after),
                   gap_size=int(gap_size), line=int(line), window_range=window_range, top=int((window_range or '0').split()[0]),
                   text_width=int(window_range.split()[3]) if window_range else 0, preview_side=preview_side,
                   height=int(height or 0), width=int(width or 0), preview_width=int(preview_width),
                   preview_height=int(preview_height))
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(1)
        connection.connect(path)
        connection.sendall(json.dumps(message).encode() + b'\n')


if __name__ == '__main__':
    try:
        event(sys.argv[1:])
    except (OSError, ValueError) as error:
        print("fail -- '" + str(error).replace("'", "''") + "'")
