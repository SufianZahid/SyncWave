"""Extension E2: reliable file transfer over UDP with Selective Repeat.

Packet:  magic (2) | type (1) | transfer id (8) | sequence number (4) | payload

* The sender keeps up to WINDOW packets in flight, each with its own timer,
  and resends only the packets whose timer expires.
* The receiver acknowledges every packet separately and buffers packets that
  arrive out of order until the gap before them is filled.
* FIN ends the transfer. FIN_ACK carries the result of the SHA-256 check.
"""

import hashlib
import math
import socket
import struct
import time
from dataclasses import dataclass

from common.filedata import remove_file

HEADER = struct.Struct("!2sB8sI")
MAGIC = b"SR"
DATA, ACK, FIN, FIN_ACK = 1, 2, 3, 4

PAYLOAD_SIZE = 1400        # header + payload stay below the 1500-byte MTU
WINDOW = 64
SOCKET_BUFFER = 1024 * 1024

INITIAL_TIMEOUT = 0.2
MIN_TIMEOUT = 0.03
MAX_TIMEOUT = 1.0
IDLE_LIMIT = 10.0          # give up after this long without any packet
LINGER = 2.0               # keep answering FIN in case our FIN_ACK was lost


class TransferFailed(OSError):
    """The other side stopped answering."""


@dataclass
class SenderStats:
    packets: int
    retransmissions: int = 0
    seconds: float = 0.0
    hash_ok: bool = False


@dataclass
class InFlight:
    packet: bytes
    sent_at: float
    deadline: float
    tries: int = 1


class RetransmissionTimer:
    """Timeout = SRTT + 4 * RTTVAR, the estimator that TCP uses."""

    def __init__(self):
        self.srtt = None
        self.rttvar = 0.0
        self.timeout = INITIAL_TIMEOUT

    def add_sample(self, rtt):
        if self.srtt is None:
            self.srtt, self.rttvar = rtt, rtt / 2
        else:
            self.rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - rtt)
            self.srtt = 0.875 * self.srtt + 0.125 * rtt
        self.timeout = min(MAX_TIMEOUT, max(MIN_TIMEOUT, self.srtt + 4 * self.rttvar))


def transfer_id(token):
    """Short id derived from the secret token, so stray packets are ignored."""
    return hashlib.sha256(token.encode()).digest()[:8]


def make_socket(host="", port=0):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCKET_BUFFER)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCKET_BUFFER)
    sock.bind((host, port))
    return sock


def receive_packet(sock, conn_id, wait):
    """Return (type, seq, payload, address), or None on timeout or a stray packet."""
    sock.settimeout(max(wait, 0.001))
    try:
        data, address = sock.recvfrom(2048)
    except (TimeoutError, ConnectionResetError):
        return None  # Windows reports ICMP "port unreachable" as a reset
    if len(data) < HEADER.size:
        return None
    magic, kind, packet_id, seq = HEADER.unpack_from(data)
    if magic != MAGIC or packet_id != conn_id:
        return None
    return kind, seq, data[HEADER.size:], address


class Sender:
    def __init__(self, sock, peer, conn_id, progress=None, start_timeout=IDLE_LIMIT):
        self.sock = sock
        self.peer = peer
        self.conn_id = conn_id
        self.progress = progress
        self.idle_limit = start_timeout  # raised once the receiver has answered
        self.timer = RetransmissionTimer()
        self.in_flight = {}              # sequence number -> InFlight
        self.last_heard = 0.0
        self.stats = None

    def send_file(self, path, size):
        """Send the file and return SenderStats."""
        total = math.ceil(size / PAYLOAD_SIZE)
        self.stats = SenderStats(packets=total)
        started = self.last_heard = time.monotonic()
        next_seq = 0
        with open(path, "rb") as file:
            while next_seq < total or self.in_flight:
                # The oldest unacknowledged packet is the base of the window.
                base = min(self.in_flight, default=next_seq)
                while next_seq < total and next_seq < base + WINDOW:
                    self._send_new(DATA, next_seq, file.read(PAYLOAD_SIZE))
                    next_seq += 1
                self._wait_for_ack(size)
        self._finish(total)
        self.stats.seconds = time.monotonic() - started
        return self.stats

    def _send_new(self, kind, seq, payload=b""):
        packet = HEADER.pack(MAGIC, kind, self.conn_id, seq) + payload
        now = time.monotonic()
        self.in_flight[seq] = InFlight(packet, now, now + self.timer.timeout)
        self.sock.sendto(packet, self.peer)

    def _receive(self):
        """Wait for a packet, at most until the earliest timer expires."""
        next_deadline = min(entry.deadline for entry in self.in_flight.values())
        packet = receive_packet(self.sock, self.conn_id, next_deadline - time.monotonic())
        now = time.monotonic()
        if packet:
            self.last_heard = now
            self.idle_limit = IDLE_LIMIT
        elif now - self.last_heard > self.idle_limit:
            raise TransferFailed("the receiver does not answer")
        return packet

    def _wait_for_ack(self, size):
        packet = self._receive()
        if packet is None:
            # Resend only when no ACK is waiting in the socket buffer.
            # Otherwise packets that did arrive would be sent again.
            self._resend_expired()
            return
        if packet[0] != ACK:
            return
        entry = self.in_flight.pop(packet[1], None)
        if entry is None:
            return  # duplicate ACK
        if entry.tries == 1:
            # Karn's rule: an ACK after a resend does not tell which copy it answers.
            self.timer.add_sample(time.monotonic() - entry.sent_at)
        if self.progress:
            done = min(self.in_flight, default=packet[1] + 1) * PAYLOAD_SIZE
            self.progress(min(done, size), size)

    def _resend_expired(self):
        now = time.monotonic()
        for entry in self.in_flight.values():
            if entry.deadline <= now:
                self.sock.sendto(entry.packet, self.peer)
                entry.tries += 1
                backoff = 2 ** min(entry.tries - 1, 5)
                entry.deadline = now + min(MAX_TIMEOUT, self.timer.timeout * backoff)
                self.stats.retransmissions += 1

    def _finish(self, total):
        self._send_new(FIN, total)
        while True:
            packet = self._receive()
            if packet and packet[0] == FIN_ACK:
                self.stats.hash_ok = packet[2] == b"\x01"
                return
            if packet is None:
                self._resend_expired()


class Receiver:
    def __init__(self, sock, conn_id, progress=None, start_timeout=IDLE_LIMIT):
        self.sock = sock
        self.conn_id = conn_id
        self.progress = progress
        self.idle_limit = start_timeout
        self._result = b"\x00"
        self._sender = None

    def receive_file(self, path, size, sha256):
        """Write the file and return True if its hash is correct.

        Call linger() afterwards, before closing the socket.
        """
        try:
            with open(path, "wb") as file:
                digest, self._sender = self._receive_data(file, size)
        except OSError:
            remove_file(path)
            raise
        hash_ok = digest == sha256
        if not hash_ok:
            remove_file(path)
        self._result = b"\x01" if hash_ok else b"\x00"
        self._send(FIN_ACK, 0, self._sender, self._result)
        return hash_ok

    def _receive_data(self, file, size):
        """Collect all packets, then return the hash once FIN arrives."""
        total = math.ceil(size / PAYLOAD_SIZE)
        digest = hashlib.sha256()
        expected = 0  # base of the receive window
        buffer = {}   # packets that arrived before their turn
        last_heard = time.monotonic()
        while True:
            packet = receive_packet(self.sock, self.conn_id, 0.5)
            if packet is None:
                if time.monotonic() - last_heard > self.idle_limit:
                    raise TransferFailed("the sender does not answer")
                continue
            last_heard = time.monotonic()
            self.idle_limit = IDLE_LIMIT
            kind, seq, payload, sender = packet
            if kind == FIN and expected == total:
                return digest.hexdigest(), sender
            if kind != DATA or seq >= min(total, expected + WINDOW):
                continue
            # Also acknowledge old packets again: their first ACK may be lost.
            self._send(ACK, seq, sender)
            if seq < expected or seq in buffer:
                continue
            buffer[seq] = payload
            while expected in buffer:
                data = buffer.pop(expected)
                file.write(data)
                digest.update(data)
                expected += 1
            if self.progress:
                self.progress(min(expected * PAYLOAD_SIZE, size), size)

    def _send(self, kind, seq, address, payload=b""):
        self.sock.sendto(HEADER.pack(MAGIC, kind, self.conn_id, seq) + payload, address)

    def linger(self):
        """Answer FIN again if our FIN_ACK was lost, like TCP's TIME_WAIT."""
        deadline = time.monotonic() + LINGER
        while (remaining := deadline - time.monotonic()) > 0:
            packet = receive_packet(self.sock, self.conn_id, remaining)
            if packet and packet[0] == FIN:
                self._send(FIN_ACK, 0, self._sender, self._result)
