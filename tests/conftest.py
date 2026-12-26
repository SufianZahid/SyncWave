"""Fixtures: a real server on free ports and clients that record their events."""

import threading
import time

import pytest

from client.core import ChatClient
from common.config import Config
from server.app import SyncWaveServer

PASSWORD = "correct horse"


class RecordingClient(ChatClient):
    """A client whose events can be waited for."""

    def __init__(self, config):
        self.events = []
        self._arrived = threading.Condition()
        super().__init__(config, self._record)

    def _record(self, kind, data):
        with self._arrived:
            self.events.append((kind, data))
            self._arrived.notify_all()

    def wait_for(self, kind, check=lambda data: True, timeout=10):
        def find():
            return next((d for k, d in self.events if k == kind and check(d)), None)

        with self._arrived:
            assert self._arrived.wait_for(lambda: find() is not None, timeout), (
                f"no {kind} event in {[k for k, _ in self.events]}")
            return find()

    def count(self, kind):
        return sum(1 for k, _ in self.events if k == kind)


class Network:
    """One server and any number of clients on loopback."""

    def __init__(self, folder, **settings):
        self.folder = folder
        self.settings = settings
        self.clients = []
        self.server = SyncWaveServer(Config(
            tcp_port=0, file_port=0, udp_port=0, bind_host="127.0.0.1",
            database=str(folder / "server.db"), storage_dir=str(folder / "stored"),
            **settings))
        self.server.start()

    def client(self):
        """A connected client that is not logged in."""
        folder = self.folder / f"downloads{len(self.clients)}"
        client = RecordingClient(Config(
            tcp_port=self.server.tcp_port, file_port=self.server.file_port,
            udp_port=self.server.presence.port, server_host="127.0.0.1",
            download_dir=str(folder), **self.settings))
        client.connect()
        self.clients.append(client)
        return client

    def user(self, name, new=True):
        client = self.client()
        if new:
            client.register(name, PASSWORD)
        client.login(name, PASSWORD)
        return client

    def wait_until_gone(self, name):
        deadline = time.monotonic() + 5
        while name in self.server.presence.online_users():
            assert time.monotonic() < deadline
            time.sleep(0.02)

    def close(self):
        for client in self.clients:
            client.close()
        self.server.stop()


@pytest.fixture
def make_network(tmp_path, monkeypatch):
    # Password hashing is slow on purpose; test_common.py covers the real value.
    monkeypatch.setattr("common.crypto.PBKDF2_ROUNDS", 1000)
    networks = []

    def make(**settings):
        networks.append(Network(tmp_path, **settings))
        return networks[-1]

    yield make
    for network in networks:
        network.close()


@pytest.fixture
def net(make_network):
    return make_network()
