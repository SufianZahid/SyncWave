"""The SyncWave server: listeners, thread cap and state shared by all sessions."""

import logging
import secrets
import socket
import threading
import time

from common import errors
from common.errors import ProtocolError
from common.framing import drain, send_msg
from server.database import Database
from server.file_channel import FileChannel
from server.presence import PresenceService
from server.session import IO_TIMEOUT, ClientSession

log = logging.getLogger("syncwave.server")

INTRODUCTION_LIFETIME = 60.0


class LoginLimiter:
    """Blocks a client address after too many wrong passwords for one user."""

    MAX_FAILURES = 5
    WINDOW = 60.0

    def __init__(self):
        self._failures = {}
        self._lock = threading.Lock()

    def _recent(self, key):
        cutoff = time.monotonic() - self.WINDOW
        return [moment for moment in self._failures.get(key, []) if moment > cutoff]

    def check(self, key):
        with self._lock:
            if len(self._recent(key)) >= self.MAX_FAILURES:
                raise ProtocolError(errors.RATE_LIMITED, "too many attempts, wait a minute")

    def record_failure(self, key):
        with self._lock:
            self._failures[key] = self._recent(key) + [time.monotonic()]

    def reset(self, key):
        with self._lock:
            self._failures.pop(key, None)


class SyncWaveServer:
    def __init__(self, config):
        self.config = config
        self.db = Database(config.database)
        self.secret = secrets.token_bytes(32)
        self.login_limiter = LoginLimiter()
        self.files = FileChannel(self)
        self._sessions = {}       # user name -> ClientSession
        self._introductions = {}  # xfer_id -> pending peer-to-peer transfer
        self._lock = threading.Lock()  # protects the two dictionaries above
        self._slots = threading.BoundedSemaphore(config.max_clients)
        self._running = True

        self._control_listener = self._listen(config.tcp_port)
        self._file_listener = self._listen(config.file_port)
        self.tcp_port = self._control_listener.getsockname()[1]
        self.file_port = self._file_listener.getsockname()[1]
        self.presence = PresenceService(config, {
            "type": "ANNOUNCE", "tcp_port": self.tcp_port, "file_port": self.file_port,
        })
        self._threads = [
            threading.Thread(target=self._accept_loop, args=(listener, handler), daemon=True)
            for listener, handler in (
                (self._control_listener, self._handle_control),
                (self._file_listener, self._handle_file),
            )
        ]

    # Starting and stopping

    def start(self):
        for thread in self._threads:
            thread.start()
        self.presence.start()
        log.info("listening: control tcp/%d, files tcp/%d, presence udp/%d",
                 self.tcp_port, self.file_port, self.presence.port)

    def stop(self):
        self._running = False
        for thread in self._threads:
            thread.join()
        self._control_listener.close()
        self._file_listener.close()
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            session.close()
        self.presence.stop()
        self._wait_for_connections()
        self.db.close()

    def _wait_for_connections(self):
        """All slots are free once every connection thread has finished."""
        deadline = time.monotonic() + IO_TIMEOUT
        for _ in range(self.config.max_clients):
            self._slots.acquire(timeout=max(0, deadline - time.monotonic()))

    def _listen(self, port):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind((self.config.bind_host, port))
        listener.listen(self.config.max_clients)
        listener.settimeout(0.5)  # wake up regularly to notice stop()
        return listener

    # Connections: one thread each, at most max_clients at the same time

    def _accept_loop(self, listener, handler):
        while self._running:
            try:
                sock, address = listener.accept()
            except TimeoutError:
                continue
            except OSError as error:
                log.warning("accept failed: %s", error)
                continue
            sock.settimeout(IO_TIMEOUT)
            if self._slots.acquire(blocking=False):
                threading.Thread(target=self._serve, args=(handler, sock, address),
                                 daemon=True).start()
            else:
                self._refuse(sock)

    def _refuse(self, sock):
        log.warning("server is full, connection refused")
        try:
            send_msg(sock, {"type": "ERROR", "code": errors.SERVER_FULL,
                            "reason": "server is full, try again later"})
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        sock.close()

    def _serve(self, handler, sock, address):
        try:
            handler(sock, address)
        except OSError as error:
            log.info("%s disconnected: %s", address, error)
        except Exception:
            log.exception("connection from %s failed", address)
        finally:
            sock.close()
            self._slots.release()

    def _handle_control(self, sock, address):
        # Send small messages at once, and notice hosts that vanished silently.
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        ClientSession(self, sock, address).run()

    def _handle_file(self, sock, address):
        try:
            self.files.handle(sock)
        except ProtocolError as error:
            log.info("%s file channel: ERROR %s", address, error)
            send_msg(sock, {"type": "ERROR", "code": error.code, "reason": error.reason})
            drain(sock)

    # Sessions

    def add_session(self, session):
        """A new login replaces an older one of the same user."""
        with self._lock:
            old = self._sessions.get(session.user)
            self._sessions[session.user] = session
            self.presence.add(session.user, session.token)
        if old:
            old.close()
        log.info("%s logged in from %s", session.user, session.address)

    def remove_session(self, session):
        if session.user is None:
            return
        with self._lock:
            if self._sessions.get(session.user) is session:
                del self._sessions[session.user]
            self.presence.remove(session.user, session.token)
        log.info("%s left", session.user)

    def deliver(self, user, message):
        """Send now if the user is connected. Return False if that failed."""
        with self._lock:
            session = self._sessions.get(user)
        if session is None:
            return False
        try:
            session.send(message)
            return True
        except OSError:
            session.close()
            return False

    def recipients_of(self, target, sender):
        """Users who receive a message to target; raises if it is not allowed."""
        if not target.startswith("#"):
            if self.db.get_user(target) is None:
                raise ProtocolError(errors.NOT_FOUND, f"no user {target}")
            return [target]
        group = target[1:]
        if not self.db.group_exists(group):
            raise ProtocolError(errors.NOT_FOUND, f"no group {target}")
        members = self.db.group_members(group)
        if sender not in members:
            raise ProtocolError(errors.FORBIDDEN, f"you are not in {target}")
        return [user for user in members if user != sender]

    # Peer-to-peer introductions

    def add_introduction(self, intro, sender, request, receiver):
        now = time.monotonic()
        with self._lock:
            for xfer_id, entry in list(self._introductions.items()):
                if now - entry["time"] > INTRODUCTION_LIFETIME:
                    del self._introductions[xfer_id]
            self._introductions[intro["xfer_id"]] = {
                "time": now, "intro": intro, "sender": sender,
                "request": request, "receiver": receiver,
            }

    def take_introduction(self, xfer_id, receiver):
        with self._lock:
            entry = self._introductions.get(xfer_id)
            if entry is None or entry["receiver"] != receiver:
                raise ProtocolError(errors.NOT_FOUND, "no such transfer")
            del self._introductions[xfer_id]
        return entry["intro"], entry["sender"], entry["request"]
