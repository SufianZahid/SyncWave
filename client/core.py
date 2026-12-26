"""The client without a user interface. The CLI, tests and experiments use it.

Everything that happens in the background is reported through
on_event(kind, data), which is called from the client's own threads.
"""

import uuid

from client.connection import ServerConnection
from client.presence import PresenceClient, discover
from client.transfers import FileTransfers
from common.crypto import derive_key, login_proof, random_hex


class ChatClient:
    def __init__(self, config, on_event):
        self.config = config
        self._on_event = on_event
        self._connection = None
        self._presence = None
        self._seen = set()  # msg_ids already shown; the server may send twice
        self.user = None
        self.file_address = None
        self.transfers = FileTransfers(self)

    def emit(self, kind, **data):
        self._on_event(kind, data)

    # Connection and account

    def connect(self):
        """Find the server by UDP; if that fails, use the configured address."""
        host, tcp_port, file_port = (
            self.config.server_host, self.config.tcp_port, self.config.file_port)
        try:
            host, announce = discover(self.config.udp_port, host)
            tcp_port, file_port = announce["tcp_port"], announce["file_port"]
        except TimeoutError:
            if not host:
                raise
        self._connection = ServerConnection(host, tcp_port, self._handle, self._closed)
        self.file_address = (host, file_port)
        return host

    @property
    def connected(self):
        return self._connection is not None and not self._connection.closed

    def close(self):
        """Log out. The receiver thread then runs _closed()."""
        self._stop_session()
        if self._connection:
            self._connection.close()

    def _stop_session(self):
        presence, self._presence = self._presence, None
        if presence:
            presence.stop()
        self.user = None

    def request(self, message, timeout=10.0):
        if not self._connection:
            raise ConnectionError("not connected to the server")
        return self._connection.request(message, timeout)

    def send(self, message):
        self._connection.send(message)

    def register(self, user, password):
        salt = random_hex()
        self.request({"type": "REGISTER", "user": user, "salt": salt,
                      "key": derive_key(password, salt)})

    def login(self, user, password):
        challenge = self.request({"type": "LOGIN_REQ", "user": user})
        key = derive_key(password, challenge["salt"])
        proof = login_proof(key, challenge["nonce"])
        reply = self.request({"type": "LOGIN", "user": user, "proof": proof})
        self.user = user
        server = (self._connection.peer_host, self.config.udp_port)
        self._presence = PresenceClient(
            server, user, reply["token"], self.config.heartbeat_interval,
            lambda users: self.emit("presence", users=users))

    # Chat

    def send_message(self, target, body):
        """Return the msg_id once the server has stored the message."""
        msg_id = uuid.uuid4().hex
        self.request({"type": "MSG", "msg_id": msg_id, "to": target, "body": body})
        return msg_id

    def group(self, action, name):
        """Create, join or leave a group and return its members."""
        return self.request({"type": "GROUP", "action": action, "group": name})["members"]

    def history(self, peer, limit=20, before_id=None):
        message = {"type": "HISTORY_REQ", "peer": peer, "limit": limit}
        if before_id:
            message["before_id"] = before_id
        return self.request(message)["messages"]

    def online_users(self):
        return self._presence.users if self._presence else []

    # Messages that arrive without a request (receiver thread)

    def _handle(self, message):
        kind = message["type"]
        if kind == "MSG":
            self._handle_chat(message)
        elif kind == "ACK":
            self.emit("delivered", msg_id=message["msg_id"], user=message["user"])
        elif kind == "FILE_NOTICE":
            self.emit("file_notice", **message)
            self.transfers.queue_download(message)
        elif kind == "PEER_INTRO" and message["role"] == "receiver":
            self.transfers.accept_from_peer(message)
        elif kind == "SYNC":
            self.emit("sync", messages=message["messages"], files=message["files"])
        elif kind == "ERROR":
            self.emit("error", code=message["code"], reason=message["reason"])

    def _handle_chat(self, message):
        if message["msg_id"] not in self._seen:
            self._seen.add(message["msg_id"])
            self.emit("message", **message)
        self.send({"type": "ACK", "msg_id": message["msg_id"]})

    def _closed(self, reason):
        was_logged_in = self.user is not None  # False after our own close()
        self._stop_session()
        if was_logged_in:
            self.emit("disconnected", reason=reason)
