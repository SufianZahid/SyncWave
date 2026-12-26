"""Unit tests for framing, configuration, hashing, login proof and validation."""

import hashlib
import json
import socket
import struct

import pytest

from common import crypto, framing, validation
from common.config import load_config
from common.errors import ProtocolError


@pytest.fixture
def pair():
    left, right = socket.socketpair()
    yield left, right
    left.close()
    right.close()


def test_frame_round_trip(pair):
    message = {"type": "MSG", "body": "سلام 👋"}
    framing.send_msg(pair[0], message)
    assert framing.recv_msg(pair[1]) == message


def test_two_frames_in_one_segment_stay_separate(pair):
    frames = b""
    for number in (1, 2):
        body = framing.encode_json({"type": "T", "n": number})
        frames += struct.pack("!I", len(body)) + body
    pair[0].sendall(frames)
    assert framing.recv_msg(pair[1])["n"] == 1
    assert framing.recv_msg(pair[1])["n"] == 2


def test_oversized_length_is_rejected_without_reading_the_body(pair):
    pair[0].sendall(struct.pack("!I", framing.MAX_FRAME + 1))
    with pytest.raises(framing.FrameTooLarge) as caught:
        framing.recv_msg(pair[1])
    assert caught.value.code == 413


@pytest.mark.parametrize("body", [b"not json", b"[1]", b"{}", b'{"type":5}', b"\xff\xfe", b"", b"[" * 60000])
def test_malformed_json_is_400(pair, body):
    pair[0].sendall(struct.pack("!I", len(body)) + body)
    with pytest.raises(ProtocolError) as caught:
        framing.recv_msg(pair[1])
    assert caught.value.code == 400


def test_closed_connection_in_the_middle_of_a_frame(pair):
    pair[0].sendall(struct.pack("!I", 100) + b"only part")
    pair[0].close()
    with pytest.raises(framing.ConnectionClosed):
        framing.recv_msg(pair[1])


def test_command_line_overrides_config_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"tcp_port": 1, "file_port": 2, "udp_port": 3}))
    config = load_config("test", ["--config", str(path), "--tcp-port", "9"])
    assert (config.tcp_port, config.file_port, config.udp_port) == (9, 2, 3)


def test_missing_ports_are_an_error(tmp_path):
    with pytest.raises(SystemExit):
        load_config("test", ["--config", str(tmp_path / "missing.json")])


def test_login_proof_depends_on_password_and_nonce():
    salt, nonce = crypto.random_hex(), crypto.random_hex()
    proof = crypto.login_proof(crypto.derive_key("secret", salt), nonce)
    assert proof == crypto.login_proof(crypto.derive_key("secret", salt), nonce)
    assert proof != crypto.login_proof(crypto.derive_key("Secret", salt), nonce)
    assert proof != crypto.login_proof(crypto.derive_key("secret", salt), crypto.random_hex())


def test_file_hash_matches_hashlib(tmp_path):
    path = tmp_path / "a.bin"
    path.write_bytes(b"\r\n\x00" * 50000)
    assert crypto.sha256_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("name", ["ab", "Has Space", "a" * 21, "sql'--", "", None, 7, "ali\n"])
def test_bad_user_names(name):
    with pytest.raises(ProtocolError):
        validation.get_name({"user": name}, "user")


@pytest.mark.parametrize("body", ["", "   ", "x" * 2001, "\ud800", None])
def test_bad_message_bodies(body):
    with pytest.raises(ProtocolError):
        validation.get_body({"body": body})


def test_file_names_cannot_leave_the_folder():
    assert validation.safe_file_name("../../etc/passwd") == "passwd"
    assert validation.safe_file_name("C:\\Windows\\x.txt") == "x.txt"
    assert validation.safe_file_name("..") == "file"
    assert validation.safe_file_name("nul.txt") == "_nul.txt"
