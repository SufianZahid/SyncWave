"""Selective Repeat over loopback, with a proxy that loses packets."""

import os
import threading

import pytest

from common import selective_repeat as sr
from common.crypto import sha256_file
from experiments.lossy_proxy import LossyProxy

CONN_ID = sr.transfer_id("test")


def transfer(tmp_path, size, loss, sha256=None):
    source, copy = tmp_path / "source.bin", tmp_path / "copy.bin"
    source.write_bytes(os.urandom(size))
    receiver_sock = sr.make_socket("127.0.0.1")
    result = {}

    def receive():
        receiver = sr.Receiver(receiver_sock, CONN_ID)
        result["ok"] = receiver.receive_file(copy, size, sha256 or sha256_file(source))
        receiver.linger()

    thread = threading.Thread(target=receive)
    thread.start()
    with LossyProxy(receiver_sock.getsockname(), loss, seed=1) as proxy:
        with sr.make_socket("127.0.0.1") as sender_sock:
            stats = sr.Sender(sender_sock, proxy.address, CONN_ID).send_file(source, size)
        thread.join()
    receiver_sock.close()
    assert result["ok"] == stats.hash_ok
    return source, copy, stats


@pytest.mark.parametrize("loss", [0.0, 0.05, 0.10, 0.30])
def test_file_arrives_intact(tmp_path, loss):
    source, copy, stats = transfer(tmp_path, 300_001, loss)
    assert stats.hash_ok
    assert copy.read_bytes() == source.read_bytes()
    if loss:
        assert stats.retransmissions > 0


@pytest.mark.parametrize("size", [0, 1, sr.PAYLOAD_SIZE, sr.PAYLOAD_SIZE + 1])
def test_edge_sizes(tmp_path, size):
    source, copy, _ = transfer(tmp_path, size, 0.0)
    assert copy.read_bytes() == source.read_bytes()


def test_wrong_hash_is_reported_and_file_deleted(tmp_path):
    _, copy, stats = transfer(tmp_path, 5000, 0.0, sha256="0" * 64)
    assert not stats.hash_ok
    assert not copy.exists()


def test_missing_receiver_is_detected(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"x" * 5000)
    with sr.make_socket("127.0.0.1") as unused, sr.make_socket("127.0.0.1") as sock:
        sender = sr.Sender(sock, unused.getsockname(), CONN_ID, start_timeout=0.5)
        with pytest.raises(sr.TransferFailed):
            sender.send_file(source, 5000)
