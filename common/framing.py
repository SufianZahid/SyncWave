"""TCP framing: a 4-byte big-endian length followed by one JSON object.

TCP is a byte stream with no message boundaries, so the length prefix tells
the receiver exactly how many bytes belong to the next message.
"""

import json
import socket
import struct
import time

from common import errors
from common.errors import ProtocolError

MAX_FRAME = 64 * 1024
DRAIN_TIME = 2.0
LENGTH_HEADER = struct.Struct("!I")  # network byte order, 4 bytes


class ConnectionClosed(ConnectionError):
    """The other side closed the TCP connection."""


class FrameTooLarge(ProtocolError):
    """The announced length is over the limit, so the stream cannot continue."""

    def __init__(self, length):
        super().__init__(errors.TOO_LARGE, f"frame of {length} bytes is too large")


def encode_json(message):
    return json.dumps(message, separators=(",", ":")).encode("utf-8")


def decode_json(data):
    """Parse one JSON object that has a string 'type' field."""
    try:
        message = json.loads(data)
    except (ValueError, RecursionError):
        raise ProtocolError(errors.MALFORMED, "invalid JSON") from None
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError(errors.MALFORMED, "expected a JSON object with a type")
    return message


def send_msg(sock, message):
    body = encode_json(message)
    if len(body) > MAX_FRAME:
        raise FrameTooLarge(len(body))
    sock.sendall(LENGTH_HEADER.pack(len(body)) + body)


def recv_exact(sock, count):
    """Read exactly count bytes; one recv() may return fewer than requested."""
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionClosed("connection closed by peer")
        data += chunk
    return bytes(data)


def recv_msg(sock):
    (length,) = LENGTH_HEADER.unpack(recv_exact(sock, LENGTH_HEADER.size))
    if length > MAX_FRAME:
        raise FrameTooLarge(length)
    return decode_json(recv_exact(sock, length))


def close_socket(sock):
    """Shut down first, so a thread blocked on this socket wakes up."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


def drain(sock):
    """Finish a connection after an ERROR when the peer may still be sending.

    Closing with unread data makes TCP send a reset, which could destroy the
    ERROR before the peer reads it. So stop sending, then discard the rest.
    """
    sock.shutdown(socket.SHUT_WR)
    sock.settimeout(DRAIN_TIME)
    deadline = time.monotonic() + DRAIN_TIME
    try:
        while time.monotonic() < deadline and sock.recv(65536):
            pass
    except TimeoutError:
        pass
