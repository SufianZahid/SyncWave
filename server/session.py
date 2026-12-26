"""One client's TCP control connection.

States: CONNECTED -> CHALLENGED (nonce sent) -> LOGGED_IN -> closed.
"""

import hashlib
import hmac
import logging
import select
import threading
import time

from common import errors
from common.crypto import login_proof, random_hex, same_secret
from common.errors import ProtocolError
from common.framing import (
    MAX_FRAME, FrameTooLarge, close_socket, drain, encode_json, recv_msg, send_msg,
)
from common.validation import (
    get_body, get_hex, get_int, get_name, get_target, get_text, safe_file_name,
    MAX_FILE_NAME,
)
from server.file_channel import file_notice

log = logging.getLogger("syncwave.session")

IO_TIMEOUT = 10.0       # a started frame must finish within this many seconds
LOGIN_TIMEOUT = 120.0   # a client that never logs in is disconnected
MAX_HISTORY = 50
MAX_ID = 2**62


def message_frame(row):
    return {"type": "MSG", "id": row["id"], "msg_id": row["msg_id"], "from": row["sender"],
            "to": row["target"], "body": row["body"], "ts": row["ts"]}


class ClientSession:
    def __init__(self, server, sock, address):
        self.server = server
        self.db = server.db
        self.sock = sock
        self.address = address
        self.user = None
        self.token = None
        self._challenge = None  # (user, nonce) after LOGIN_REQ
        self._send_lock = threading.Lock()  # many threads send to this client
        self._public_handlers = {
            "REGISTER": self._register,
            "LOGIN_REQ": self._login_request,
            "LOGIN": self._login,
        }
        self._private_handlers = {
            "MSG": self._message,
            "ACK": self._ack,
            "GROUP": self._group,
            "HISTORY_REQ": self._history,
            "FILE_OFFER": self._file_offer,
            "P2P_REQUEST": self._p2p_request,
            "PEER_READY": self._peer_ready,
        }

    # Connection handling

    def run(self):
        try:
            while self._wait_for_data():
                if not self._handle_one_message():
                    break
        finally:
            self.server.remove_session(self)
            self.close()

    def _wait_for_data(self):
        timeout = None if self.user else LOGIN_TIMEOUT
        readable, _, _ = select.select([self.sock], [], [], timeout)
        return bool(readable)

    def _handle_one_message(self):
        """Return False when the connection cannot continue."""
        request = {}
        try:
            request = recv_msg(self.sock)
            self._dispatch(request)
        except FrameTooLarge as error:
            # The oversized body was not read, so the next frame cannot be found.
            self._send_error(error, request)
            drain(self.sock)
            return False
        except ProtocolError as error:
            self._send_error(error, request)
        except OSError:
            raise
        except Exception:
            log.exception("bug while handling %s", request.get("type"))
            self._send_error(ProtocolError(errors.INTERNAL, "server error"), request)
        return True

    def _dispatch(self, request):
        kind = request["type"]
        if kind in self._public_handlers:
            if self.user:
                raise ProtocolError(errors.MALFORMED, "already logged in")
            self._public_handlers[kind](request)
        elif kind in self._private_handlers:
            if not self.user:
                raise ProtocolError(errors.LOGIN_FAILED, "log in first")
            self._private_handlers[kind](request)
        else:
            raise ProtocolError(errors.MALFORMED, "unknown message type")

    def send(self, message):
        with self._send_lock:
            send_msg(self.sock, message)

    def close(self):
        close_socket(self.sock)

    def _reply(self, request, message):
        """Echo req_id, so the client can match the answer to its request."""
        req_id = request.get("req_id")
        if isinstance(req_id, int):
            message["req_id"] = req_id
        self.send(message)

    def _send_error(self, error, request):
        log.info("%s %s: ERROR %s", self.address, self.user or "-", error)
        self._reply(request, {"type": "ERROR", "code": error.code, "reason": error.reason})

    # Account and login

    def _register(self, request):
        user = get_name(request, "user")
        salt = get_hex(request, "salt", 16)
        key = get_hex(request, "key", 32)
        if not self.db.add_user(user, salt, key):
            raise ProtocolError(errors.CONFLICT, "user name is taken")
        log.info("registered %s", user)
        self._reply(request, {"type": "REGISTER_OK", "user": user})

    def _login_request(self, request):
        user = get_name(request, "user")
        self.server.login_limiter.check((self.address[0], user))
        account = self.db.get_user(user)
        nonce = random_hex()
        self._challenge = (user, nonce)
        salt = account["salt"] if account else self._fake_salt(user)
        self._reply(request, {"type": "CHALLENGE", "salt": salt, "nonce": nonce})

    def _fake_salt(self, user):
        """Same reply for unknown users, so names cannot be probed at login."""
        digest = hmac.new(self.server.secret, user.encode(), hashlib.sha256)
        return digest.hexdigest()[:32]

    def _login(self, request):
        user = get_name(request, "user")
        proof = get_hex(request, "proof", 32)
        challenge, self._challenge = self._challenge, None  # a nonce works once
        if challenge is None or challenge[0] != user:
            raise ProtocolError(errors.MALFORMED, "send LOGIN_REQ first")

        limit_key = (self.address[0], user)
        self.server.login_limiter.check(limit_key)
        account = self.db.get_user(user)
        if account is None or not same_secret(login_proof(account["key"], challenge[1]), proof):
            self.server.login_limiter.record_failure(limit_key)
            raise ProtocolError(errors.LOGIN_FAILED, "wrong user name or password")

        self.server.login_limiter.reset(limit_key)
        self.user = user
        self.token = random_hex()
        self.server.add_session(self)
        self._reply(request, {"type": "AUTH_OK", "user": user, "token": self.token})
        self._send_offline_items()

    def _send_offline_items(self):
        messages = self.db.queued_messages(self.user)
        files = self.db.queued_files(self.user)
        self.send({"type": "SYNC", "messages": len(messages), "files": len(files)})
        for row in messages:
            self.send(message_frame(row))
        for row in files:
            self.send(file_notice(row, row["token"]))

    # Messages and groups

    def _message(self, request):
        started = time.perf_counter()
        msg_id = get_text(request, "msg_id", 64)
        target = get_target(request)
        body = get_body(request)
        stored = self.db.get_message(msg_id)
        if stored:
            # A client may resend after a broken connection; store it only once.
            if stored["sender"] != self.user:
                raise ProtocolError(errors.CONFLICT, "msg_id is already used")
            self._reply(request, {"type": "ACK", "msg_id": msg_id, "status": "stored"})
            return

        recipients = self.server.recipients_of(target, self.user)
        self.db.store_message(msg_id, self.user, target, body, recipients)
        self._reply(request, {"type": "ACK", "msg_id": msg_id, "status": "stored"})
        frame = message_frame(self.db.get_message(msg_id))
        for user in recipients:
            self.server.deliver(user, frame)
        elapsed_ms = (time.perf_counter() - started) * 1000
        log.info("MSG %s %s->%s: %.2f ms", msg_id, self.user, target, elapsed_ms)

    def _ack(self, request):
        """The recipient has the message: stop queueing it and tell the sender."""
        msg_id = get_text(request, "msg_id", 64)
        if self.db.mark_delivered(msg_id, self.user):
            sender = self.db.get_message(msg_id)["sender"]
            self.server.deliver(sender, {"type": "ACK", "msg_id": msg_id,
                                         "status": "delivered", "user": self.user})

    def _group(self, request):
        action = get_text(request, "action")
        group = get_name(request, "group")
        if action == "create":
            if not self.db.create_group(group, self.user):
                raise ProtocolError(errors.CONFLICT, "group already exists")
        elif not self.db.group_exists(group):
            raise ProtocolError(errors.NOT_FOUND, "no such group")
        elif action == "join":
            self.db.join_group(group, self.user)
        elif action == "leave":
            if not self.db.leave_group(group, self.user):
                raise ProtocolError(errors.FORBIDDEN, "you are not in this group")
        else:
            raise ProtocolError(errors.MALFORMED, "action must be create, join or leave")
        self._reply(request, {"type": "GROUP", "action": action, "group": group,
                              "members": self.db.group_members(group)})

    def _history(self, request):
        target = get_target(request, "peer")
        limit = get_int(request, "limit", 1, MAX_HISTORY)
        before_id = MAX_ID
        if "before_id" in request:
            before_id = get_int(request, "before_id", 1, MAX_ID)
        if target.startswith("#"):
            self.server.recipients_of(target, self.user)  # raises if not a member
            rows = self.db.group_history(target, before_id, limit)
        else:
            rows = self.db.private_history(self.user, target, before_id, limit)

        response = {"type": "HISTORY_RESP", "peer": target,
                    "messages": [message_frame(row) for row in rows]}
        # Drop the oldest messages if the answer would not fit in one frame.
        while len(encode_json(response)) > MAX_FRAME - 100:
            response["messages"].pop(0)
        self._reply(request, response)

    # Files

    def _file_details(self, request):
        max_size = self.server.config.max_file_mb * 1024 * 1024
        size = get_int(request, "size", 0, MAX_ID)
        if size > max_size:
            raise ProtocolError(errors.TOO_LARGE,
                                f"files are limited to {self.server.config.max_file_mb} MB")
        return {
            "name": safe_file_name(get_text(request, "name", MAX_FILE_NAME)),
            "size": size,
            "sha256": get_hex(request, "sha256", 32),
        }

    def _file_offer(self, request):
        target = get_target(request)
        self.server.recipients_of(target, self.user)  # raises if not allowed
        file = self._file_details(request)
        xfer_id, token = random_hex(), random_hex()
        self.db.add_file(xfer_id, self.user, target, file["name"], file["size"],
                         file["sha256"], token)
        self._reply(request, {"type": "FILE_OK", "xfer_id": xfer_id, "token": token})

    # Peer-to-peer (E1 and E2): the server only introduces the two clients

    def _p2p_request(self, request):
        target = get_name(request, "to")
        transport = get_text(request, "transport")
        if transport not in ("tcp", "udp"):
            raise ProtocolError(errors.MALFORMED, "transport must be tcp or udp")
        if target == self.user:
            raise ProtocolError(errors.MALFORMED, "cannot send a file to yourself")
        file = self._file_details(request)
        intro = {"type": "PEER_INTRO", "role": "receiver", "xfer_id": random_hex(),
                 "token": random_hex(), "from": self.user, "transport": transport, **file}
        self.server.add_introduction(intro, self, request, target)
        if not self.server.deliver(target, intro):
            raise ProtocolError(errors.NOT_FOUND, f"{target} is not online")

    def _peer_ready(self, request):
        """The receiver listens now: give its address to the waiting sender."""
        xfer_id = get_hex(request, "xfer_id", 16)
        port = get_int(request, "port", 1, 65535)
        intro, sender, original = self.server.take_introduction(xfer_id, self.user)
        try:
            sender._reply(original, {
                "type": "PEER_INTRO", "role": "sender", "xfer_id": xfer_id,
                "token": intro["token"], "host": self.address[0], "port": port,
            })
        except OSError:
            log.info("sender of %s left before the introduction", xfer_id)
