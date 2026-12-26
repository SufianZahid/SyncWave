"""File transfers: through the server (relay) or directly between clients.

Modes for sending: "relay" (default), "tcp" (extension E1, peer to peer) and
"udp" (extension E2, peer to peer with Selective Repeat).
"""

import os
import queue
import socket
import threading

from common import errors, selective_repeat
from common.crypto import random_hex, same_secret, sha256_file
from common.errors import ProtocolError
from common.filedata import receive_file_bytes, remove_file, send_file_bytes
from common.framing import recv_msg, send_msg
from common.validation import safe_file_name

IO_TIMEOUT = 10.0


class PeerUnreachable(Exception):
    """The direct path failed, so the file must go through the server."""


class FileTransfers:
    def __init__(self, client):
        self._client = client
        self._folder = client.config.download_dir
        self._name_lock = threading.Lock()
        self._jobs = queue.Queue()
        threading.Thread(target=self._work, daemon=True).start()

    # Worker thread: chat continues while files move

    def _work(self):
        while True:
            job, args = self._jobs.get()
            try:
                job(*args)
            except (OSError, ProtocolError) as error:
                self._client.emit("file_failed", reason=str(error))

    def queue_send(self, target, path, mode):
        self._jobs.put((self.send, (target, path, mode)))

    def queue_download(self, notice):
        self._jobs.put((self.download, (notice,)))

    # Sending

    def send(self, target, path, mode="relay"):
        """Send one file, wait until it is done and return the mode that was used."""
        details = {
            "to": target,
            "name": os.path.basename(path),
            "size": os.path.getsize(path),
            "sha256": sha256_file(path),
        }
        if mode != "relay":
            try:
                stats = self._send_to_peer(path, details, mode)
                self._report_sent(details, mode, stats)
                return mode
            except PeerUnreachable as error:
                self._client.emit("p2p_fallback", reason=str(error))
        self._send_to_server(path, details)
        self._report_sent(details, "relay", None)
        return "relay"

    def _report_sent(self, details, mode, stats):
        self._client.emit("file_sent", name=details["name"], to=details["to"],
                          mode=mode, stats=stats)

    def _progress(self, name):
        return lambda done, size: self._client.emit(
            "progress", name=name, done=done, size=size)

    def _send_to_server(self, path, details):
        offer = self._client.request({"type": "FILE_OFFER", **details})
        with self._open_file_channel() as sock:
            self._put_file(sock, path, details, offer)

    def _open_file_channel(self):
        return socket.create_connection(self._client.file_address, IO_TIMEOUT)

    def _put_file(self, sock, path, details, ticket):
        """FILE_PUT header, raw bytes, then wait for the receiver's hash check."""
        send_msg(sock, {"type": "FILE_PUT", "xfer_id": ticket["xfer_id"],
                        "token": ticket["token"]})
        send_file_bytes(sock, path, details["size"], self._progress(details["name"]))
        self._check_result(recv_msg(sock))

    def _check_result(self, reply):
        if reply["type"] == "ERROR":
            raise ProtocolError(reply["code"], reply["reason"])
        if reply.get("status") != "OK":
            raise ProtocolError(errors.HASH_MISMATCH, "file was damaged on the way")

    def _send_to_peer(self, path, details, transport):
        try:
            intro = self._client.request(
                {"type": "P2P_REQUEST", "transport": transport, **details},
                self._client.config.p2p_timeout)
        except TimeoutError:
            raise PeerUnreachable("the other client did not open a port") from None
        except ProtocolError as error:
            if error.code != errors.NOT_FOUND:
                raise
            raise PeerUnreachable(error.reason) from None
        address = (intro["host"], intro["port"])
        if transport == "tcp":
            return self._send_over_tcp(address, path, details, intro)
        return self._send_over_udp(address, path, details, intro)

    def _send_over_tcp(self, address, path, details, intro):
        try:
            sock = socket.create_connection(address, self._client.config.p2p_timeout)
        except OSError as error:
            raise PeerUnreachable(f"no direct connection: {error}") from None
        with sock:
            sock.settimeout(IO_TIMEOUT)
            self._put_file(sock, path, details, intro)

    def _send_over_udp(self, address, path, details, intro):
        with selective_repeat.make_socket() as sock:
            sender = selective_repeat.Sender(
                sock, address, selective_repeat.transfer_id(intro["token"]),
                self._progress(details["name"]), self._client.config.p2p_timeout)
            try:
                stats = sender.send_file(path, details["size"])
            except selective_repeat.TransferFailed as error:
                raise PeerUnreachable(str(error)) from None
        if not stats.hash_ok:
            raise ProtocolError(errors.HASH_MISMATCH, "file was damaged on the way")
        return stats

    # Receiving from the server

    def download(self, notice):
        partial = self._partial_path()
        with self._open_file_channel() as sock:
            send_msg(sock, {"type": "FILE_GET", "xfer_id": notice["xfer_id"],
                            "token": notice["token"]})
            header = recv_msg(sock)
            if header["type"] == "ERROR":
                raise ProtocolError(header["code"], header["reason"])
            self._receive_and_confirm(sock, partial, notice, "relay")

    def _receive_and_confirm(self, sock, partial, file, mode):
        """Receive the raw bytes, check the hash and answer FILE_DONE."""
        digest = receive_file_bytes(sock, partial, file["size"], self._progress(file["name"]))
        hash_ok = digest == file["sha256"]
        status = "OK" if hash_ok else errors.HASH_MISMATCH
        send_msg(sock, {"type": "FILE_DONE", "xfer_id": file["xfer_id"], "status": status})
        if not hash_ok:
            remove_file(partial)
            raise ProtocolError(errors.HASH_MISMATCH, f"{file['name']} arrived damaged")
        self._keep(partial, file, mode)

    def _partial_path(self):
        os.makedirs(self._folder, exist_ok=True)
        return os.path.join(self._folder, random_hex(8) + ".part")

    def _keep(self, partial, file, mode):
        """Give a finished download its real name without overwriting a file."""
        name = safe_file_name(file["name"])
        stem, extension = os.path.splitext(name)
        with self._name_lock:
            path = os.path.join(self._folder, name)
            number = 1
            while os.path.exists(path):
                path = os.path.join(self._folder, f"{stem} ({number}){extension}")
                number += 1
            os.replace(partial, path)
        self._client.emit("file_received", name=name, path=path, mode=mode,
                          size=file["size"], **{"from": file["from"]})

    # Receiving directly from another client

    def accept_from_peer(self, intro):
        """Runs in its own thread, so two clients can send to each other at once."""
        threading.Thread(target=self._receive_from_peer, args=(intro,), daemon=True).start()

    def _receive_from_peer(self, intro):
        receive = self._receive_over_tcp if intro["transport"] == "tcp" else self._receive_over_udp
        try:
            receive(intro)
        except (OSError, ProtocolError) as error:
            self._client.emit("file_failed", reason=f"direct transfer: {error}")

    def _tell_ready(self, intro, sock):
        self._client.send({"type": "PEER_READY", "xfer_id": intro["xfer_id"],
                           "port": sock.getsockname()[1]})

    def _receive_over_tcp(self, intro):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("", self._client.config.p2p_port))
            listener.listen(1)
            listener.settimeout(self._client.config.p2p_timeout)
            self._tell_ready(intro, listener)
            sock, _ = listener.accept()
        with sock:
            sock.settimeout(IO_TIMEOUT)
            header = recv_msg(sock)
            if header["type"] != "FILE_PUT" or not same_secret(
                    str(header.get("token")), intro["token"]):
                raise ProtocolError(errors.FORBIDDEN, "wrong token")
            self._receive_and_confirm(sock, self._partial_path(), intro, "tcp")

    def _receive_over_udp(self, intro):
        with selective_repeat.make_socket(port=self._client.config.p2p_port) as sock:
            self._tell_ready(intro, sock)
            partial = self._partial_path()
            receiver = selective_repeat.Receiver(
                sock, selective_repeat.transfer_id(intro["token"]),
                self._progress(intro["name"]), self._client.config.p2p_timeout)
            hash_ok = receiver.receive_file(partial, intro["size"], intro["sha256"])
            if hash_ok:
                self._keep(partial, intro, "udp")
            receiver.linger()
        if not hash_ok:
            raise ProtocolError(errors.HASH_MISMATCH, f"{intro['name']} arrived damaged")
