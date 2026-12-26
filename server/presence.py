"""UDP side of the server: discovery replies, heartbeats and the online list."""

import logging
import socket
import threading
import time
from dataclasses import dataclass

from common.crypto import same_secret
from common.errors import ProtocolError
from common.framing import decode_json, encode_json
from common.validation import get_int, get_text

log = logging.getLogger("syncwave.udp")

MAX_DATAGRAM = 65535
SWEEP_INTERVAL = 0.5  # how often timeouts are checked, in seconds


@dataclass
class OnlineUser:
    token: str
    last_seen: float
    address: tuple | None = None  # UDP address, known after the first heartbeat
    last_seq: int = 0
    online: bool = True


class PresenceService:
    def __init__(self, config, announce):
        self._announce = announce  # fields of the ANNOUNCE reply
        self._interval = config.heartbeat_interval
        self._timeout = config.presence_timeout
        self._users = {}
        self._lock = threading.Lock()
        self._changed = False
        self._seq = 0
        self._running = True
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind((config.bind_host, config.udp_port))
        self._sock.settimeout(SWEEP_INTERVAL)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._run, name="udp", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._running = False
        self._thread.join()
        self._sock.close()

    def add(self, user, token):
        with self._lock:
            self._users[user] = OnlineUser(token, time.monotonic())
            self._changed = True

    def remove(self, user, token):
        """The token check stops an old session from removing a newer one."""
        with self._lock:
            if user in self._users and self._users[user].token == token:
                del self._users[user]
                self._changed = True

    def online_users(self):
        with self._lock:
            return sorted(name for name, user in self._users.items() if user.online)

    def _run(self):
        last_push = 0.0
        while self._running:
            self._receive_one()
            now = time.monotonic()
            self._expire_silent_users(now)
            if self._changed or now - last_push >= self._interval:
                self._push_online_list()
                last_push = now

    def _receive_one(self):
        try:
            data, address = self._sock.recvfrom(MAX_DATAGRAM)
            message = decode_json(data)
            if message["type"] == "DISCOVER":
                self._sock.sendto(encode_json(self._announce), address)
            elif message["type"] == "HEARTBEAT":
                self._handle_heartbeat(message, address)
        except ProtocolError as error:
            log.warning("ignored bad datagram: %s", error)
        except OSError:
            pass  # timeout, or ICMP "port unreachable" from a client that left

    def _handle_heartbeat(self, message, address):
        name = get_text(message, "user")
        token = get_text(message, "token")
        seq = get_int(message, "seq", 1, 2**31)
        with self._lock:
            user = self._users.get(name)
            if user is None or not same_secret(user.token, token) or seq <= user.last_seq:
                return
            if not user.online or user.address != address:
                self._changed = True
            user.address = address
            user.last_seq = seq
            user.last_seen = time.monotonic()
            user.online = True

    def _expire_silent_users(self, now):
        with self._lock:
            for name, user in self._users.items():
                if user.online and now - user.last_seen > self._timeout:
                    user.online = False
                    self._changed = True
                    log.info("%s is offline: no heartbeat", name)

    def _push_online_list(self):
        names = self.online_users()
        with self._lock:
            self._changed = False
            self._seq += 1
            addresses = [user.address for user in self._users.values() if user.address]
        datagram = encode_json({"type": "PRESENCE", "seq": self._seq, "users": names})
        for address in addresses:
            try:
                self._sock.sendto(datagram, address)
            except OSError as error:
                log.warning("presence to %s failed: %s", address, error)
