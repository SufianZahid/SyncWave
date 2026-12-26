"""Bad input must be answered with ERROR and must never stop the server."""

import socket
import struct
import threading

import pytest

from common.framing import encode_json, recv_msg, send_msg


def raw_connection(port):
    sock = socket.create_connection(("127.0.0.1", port), 5)
    return sock


def frame(body):
    return struct.pack("!I", len(body)) + body


def assert_alive(net):
    ali = net.user("alive")
    ali.send_message("alive", "ping")
    ali.wait_for("message")


@pytest.mark.parametrize("body", [
    b"garbage", b"[" * 60000, b"{}", b"null", b'{"type":"NOPE"}',
    b'{"type":"REGISTER"}', b'{"type":"REGISTER","user":["x"],"salt":1,"key":{}}',
    b'{"type":"LOGIN","user":"ali","proof":"zz"}', b'{"type":"LOGIN_REQ","user":"\\ud800"}',
])
def test_malformed_frame_gets_400_and_the_connection_survives(net, body):
    with raw_connection(net.server.tcp_port) as sock:
        for _ in range(2):
            sock.sendall(frame(body))
            assert recv_msg(sock)["code"] == 400
    assert_alive(net)


def test_oversized_frame_gets_413(net):
    with raw_connection(net.server.tcp_port) as sock:
        sock.sendall(struct.pack("!I", 0xFFFFFFFF) + b"x" * 100_000)
        assert recv_msg(sock)["code"] == 413
    assert_alive(net)


def test_wrong_types_after_login(net):
    ali = net.user("ali")
    for request in (
        {"type": "MSG", "msg_id": 5, "to": "ali", "body": "x"},
        {"type": "MSG", "msg_id": "1", "to": "ali", "body": "\ud800"},
        {"type": "HISTORY_REQ", "peer": "ali", "limit": 10**30},
        {"type": "HISTORY_REQ", "peer": "ali", "limit": True},
        {"type": "FILE_OFFER", "to": "ali", "name": "x", "size": -1, "sha256": "0" * 64},
        {"type": "GROUP", "action": "drop", "group": "abc"},
        {"type": "P2P_REQUEST", "to": "ali", "transport": "ftp"},
    ):
        with pytest.raises(Exception) as caught:
            ali.request(request)
        assert caught.value.code in (400, 404), request
    assert_alive(net)


def test_abrupt_disconnects(net):
    for data in (b"", b"\x00", struct.pack("!I", 500) + b"half"):
        raw_connection(net.server.tcp_port).sendall(data)
    assert_alive(net)


def test_file_channel_needs_a_valid_token(net):
    with raw_connection(net.server.file_port) as sock:
        send_msg(sock, {"type": "FILE_GET", "xfer_id": "0" * 32, "token": "0" * 32})
        assert recv_msg(sock)["code"] == 403


def test_bad_udp_datagrams_are_ignored(net):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(5)
        address = ("127.0.0.1", net.server.presence.port)
        for data in (b"", b"junk", b'{"type":"HEARTBEAT"}',
                     encode_json({"type": "HEARTBEAT", "user": "ali", "token": "x", "seq": 1})):
            sock.sendto(data, address)
        sock.sendto(encode_json({"type": "DISCOVER"}), address)
        assert b"ANNOUNCE" in sock.recv(1000)
    assert net.server.presence.online_users() == []


def test_full_server_answers_503(make_network):
    net = make_network(max_clients=2)
    with raw_connection(net.server.tcp_port) as one, raw_connection(net.server.tcp_port) as two:
        for sock in (one, two):  # an answer proves that the slot is taken
            sock.sendall(frame(b"x"))
            recv_msg(sock)
        with raw_connection(net.server.tcp_port) as third:
            assert recv_msg(third)["code"] == 503


def test_thirty_clients_at_once(net):
    clients = []
    threads = [threading.Thread(target=lambda n=n: clients.append(net.user(f"user{n:02}")))
               for n in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(clients) == 30
    clients[0].group("create", "all")
    for client in clients[1:]:
        client.group("join", "all")
    clients[0].send_message("#all", "hello everyone")
    for client in clients[1:]:
        client.wait_for("message")
