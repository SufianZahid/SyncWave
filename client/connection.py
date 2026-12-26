"""TCP control connection to the server, with a receiver thread."""

import itertools
import queue
import select
import socket
import threading

from common.errors import ProtocolError
from common.framing import close_socket, recv_msg, send_msg

IO_TIMEOUT = 10.0


class ServerConnection:
    """Matches replies to requests by req_id; other messages go to on_message."""

    def __init__(self, host, port, on_message, on_closed):
        self._on_message = on_message
        self._on_closed = on_closed
        self._request_ids = itertools.count(1)
        self._waiting = {}  # req_id -> queue for the reply
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self.closed = False
        self._sock = socket.create_connection((host, port), IO_TIMEOUT)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.peer_host = self._sock.getpeername()[0]
        threading.Thread(target=self._receive_loop, daemon=True).start()

    def send(self, message):
        with self._send_lock:
            send_msg(self._sock, message)

    def request(self, message, timeout=IO_TIMEOUT):
        """Send a message and return its reply. An ERROR reply is raised."""
        req_id = next(self._request_ids)
        replies = queue.Queue()
        with self._lock:
            if self.closed:
                raise ConnectionError("not connected to the server")
            self._waiting[req_id] = replies
        try:
            self.send({**message, "req_id": req_id})
            reply = replies.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("the server did not answer in time") from None
        finally:
            with self._lock:
                self._waiting.pop(req_id, None)
        if reply is None:
            raise ConnectionError("connection to the server was lost")
        if reply["type"] == "ERROR":
            raise ProtocolError(reply["code"], reply["reason"])
        return reply

    def close(self):
        close_socket(self._sock)

    def _receive_loop(self):
        reason = "connection closed"
        try:
            while True:
                select.select([self._sock], [], [])
                message = recv_msg(self._sock)
                with self._lock:
                    replies = self._waiting.get(message.get("req_id"))
                if replies:
                    replies.put(message)
                else:
                    self._on_message(message)
        except (OSError, ValueError, ProtocolError) as error:
            reason = str(error)  # ValueError: the socket was closed locally
        finally:
            with self._lock:
                self.closed = True
                for replies in self._waiting.values():
                    replies.put(None)
            self._sock.close()
            self._on_closed(reason)
