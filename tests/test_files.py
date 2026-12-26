"""Functional tests: files by relay, peer to peer (E1) and over UDP (E2)."""

import os

import pytest

from common.errors import ProtocolError


@pytest.fixture
def one_mb(tmp_path):
    path = tmp_path / "photo.jpg"
    path.write_bytes(os.urandom(1024 * 1024))
    return path


def stored_files(net):
    return os.listdir(net.folder / "stored")


def assert_received(client, source, mode):
    event = client.wait_for("file_received")
    assert event["mode"] == mode
    with open(event["path"], "rb") as file:
        assert file.read() == source.read_bytes()


def test_relay(net, one_mb):
    ali, sara = net.user("ali"), net.user("sara")
    assert ali.transfers.send("sara", str(one_mb)) == "relay"
    assert_received(sara, one_mb, "relay")
    assert ali.count("progress") > 1


@pytest.mark.parametrize("mode", ["tcp", "udp"])
def test_direct_transfer_does_not_touch_the_server(net, one_mb, mode):
    ali, sara = net.user("ali"), net.user("sara")
    assert ali.transfers.send("sara", str(one_mb), mode) == mode
    assert_received(sara, one_mb, mode)
    assert stored_files(net) == []


@pytest.mark.parametrize("mode", ["tcp", "udp"])
def test_unreachable_peer_falls_back_to_relay(make_network, one_mb, mode, monkeypatch):
    net = make_network(p2p_timeout=0.5)
    ali, sara = net.user("ali"), net.user("sara")
    # As behind a firewall: the receiver never opens a port.
    monkeypatch.setattr(sara.transfers, "accept_from_peer", lambda intro: None)
    assert ali.transfers.send("sara", str(one_mb), mode) == "relay"
    ali.wait_for("p2p_fallback")
    assert_received(sara, one_mb, "relay")


def test_offline_user_gets_the_file_after_login(net, one_mb):
    ali, sara = net.user("ali"), net.user("sara")
    sara.close()
    net.wait_until_gone("sara")
    assert ali.transfers.send("sara", str(one_mb), "tcp") == "relay"
    sara = net.user("sara", new=False)
    assert sara.wait_for("sync")["files"] == 1
    assert_received(sara, one_mb, "relay")


def test_group_file_reaches_every_member(net, one_mb):
    ali, sara, omar = net.user("ali"), net.user("sara"), net.user("omar")
    ali.group("create", "lab")
    sara.group("join", "lab")
    omar.group("join", "lab")
    ali.transfers.send("#lab", str(one_mb))
    assert_received(sara, one_mb, "relay")
    assert_received(omar, one_mb, "relay")


def test_changed_file_is_rejected_with_422(net, one_mb, monkeypatch):
    ali, sara = net.user("ali"), net.user("sara")
    monkeypatch.setattr("client.transfers.sha256_file", lambda path: "0" * 64)
    with pytest.raises(ProtocolError) as caught:
        ali.transfers.send("sara", str(one_mb))
    assert caught.value.code == 422
    assert stored_files(net) == []
    assert sara.count("file_notice") == 0


def test_file_over_the_limit_is_rejected_with_413(make_network, tmp_path):
    net = make_network(max_file_mb=1)
    ali = net.user("ali")
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (1024 * 1024 + 1))
    with pytest.raises(ProtocolError) as caught:
        ali.transfers.send("ali", str(big))
    assert caught.value.code == 413


def test_same_name_twice_does_not_overwrite(net, tmp_path):
    ali, sara = net.user("ali"), net.user("sara")
    path = tmp_path / "notes.txt"
    for text in ("first", "second"):
        path.write_text(text)
        ali.transfers.send("sara", str(path))
        sara.wait_for("file_received", lambda d: open(d["path"]).read() == text)
    assert sorted(os.listdir(sara.config.download_dir)) == ["notes (1).txt", "notes.txt"]
