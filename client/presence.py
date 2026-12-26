"""UDP side of the client: server discovery, heartbeats and the online list."""

import socket
import threading
import time

from common.errors import ProtocolError
from common.framing import decode_json, encode_json


def discover(udp_port, server_host="", timeout=2.0):
    """Return (host, ANNOUNCE message) or raise TimeoutError.

    Routers do not forward broadcasts, so a client in another subnet must
    know server_host and sends DISCOVER to it by unicast.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.5)
        target = (server_host or "255.255.255.255", udp_port)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                sock.sendto(encode_json({"type": "DISCOVER"}), target)
                data, address = sock.recvfrom(65535)
                message = decode_json(data)
            except (OSError, ProtocolError):
                continue  # UDP may lose either datagram, so ask again
            if message["type"] == "ANNOUNCE":
                return address[0], message
    raise TimeoutError("no server answered DISCOVER")


class PresenceClient:
    """Sends a heartbeat regularly and receives the numbered online list."""

    def __init__(self, server, user, token, interval, on_change):
        self._user = user
        self._token = token
        self._interval = interval
        self._on_change = on_change
        self._running = True
        self._last_seq = 0
        self.users = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.connect(server)  # accept datagrams from the server only
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        self._thread.join()
        self._sock.close()

    def _run(self):
        next_heartbeat = 0.0
        seq = 0
        while self._running:
            if time.monotonic() >= next_heartbeat:
                seq += 1
                self._send_heartbeat(seq)
                next_heartbeat = time.monotonic() + self._interval
            self._receive()

    def _send_heartbeat(self, seq):
        heartbeat = {"type": "HEARTBEAT", "user": self._user, "token": self._token, "seq": seq}
        try:
            self._sock.send(encode_json(heartbeat))
        except OSError:
            pass  # the next heartbeat may succeed

    def _receive(self):
        try:
            message = decode_json(self._sock.recv(65535))
        except (OSError, ProtocolError):
            return
        # UDP can reorder datagrams: ignore a list older than the current one.
        if message["type"] == "PRESENCE" and message["seq"] > self._last_seq:
            self._last_seq = message["seq"]
            if message["users"] != self.users:
                self.users = message["users"]
                self._on_change(self.users)
