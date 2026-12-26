"""Send and receive the raw bytes that follow a file header on TCP."""

import hashlib
import os

from common.crypto import FILE_CHUNK
from common.framing import ConnectionClosed


def send_file_bytes(sock, path, size, progress=None):
    """Send exactly size bytes of the file."""
    sent = 0
    with open(path, "rb") as file:
        while sent < size:
            chunk = file.read(min(FILE_CHUNK, size - sent))
            if not chunk:
                raise OSError("file became shorter during the transfer")
            sock.sendall(chunk)
            sent += len(chunk)
            if progress:
                progress(sent, size)


def receive_file_bytes(sock, path, size, progress=None):
    """Write exactly size bytes to path and return their SHA-256.

    A partial file is deleted if the connection breaks.
    """
    digest = hashlib.sha256()
    received = 0
    try:
        with open(path, "wb") as file:
            while received < size:
                chunk = sock.recv(min(FILE_CHUNK, size - received))
                if not chunk:
                    raise ConnectionClosed("connection closed during the transfer")
                file.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                if progress:
                    progress(received, size)
    except OSError:
        remove_file(path)
        raise
    return digest.hexdigest()


def remove_file(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
