"""Helpers shared by the experiments.

An experiment talks to a server and to a "peer" (experiments/peer.py) that
answers it. With --local both are started here as separate processes on
loopback; in the lab they run on their own hosts.
"""

import argparse
import csv
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import time

from client.core import ChatClient
from common import errors
from common.config import load_config
from common.errors import ProtocolError

PASSWORD = "benchmark only"
PEER = "bench_peer"
RUNS = 3


def parse_arguments(description):
    """Return (args, config). Unknown options are passed on to the config loader."""
    parser = argparse.ArgumentParser(description=description, add_help=False)
    parser.add_argument("--local", action="store_true",
                        help="start a server and a peer on loopback")
    parser.add_argument("--label", default="loopback",
                        help="condition, for example same_subnet or router_loss5")
    args, rest = parser.parse_known_args()
    if args.local:
        return args, None
    return args, load_config(description, rest)


def free_port(kind):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class LocalLab:
    """A server process and a peer process on loopback, in a temporary folder."""

    def __init__(self):
        self._folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._processes = []

    def __enter__(self):
        folder = self._folder.name
        settings = {
            "server_host": "127.0.0.1", "bind_host": "127.0.0.1",
            "tcp_port": free_port(socket.SOCK_STREAM),
            "file_port": free_port(socket.SOCK_STREAM),
            "udp_port": free_port(socket.SOCK_DGRAM),
            "database": os.path.join(folder, "server.db"),
            "storage_dir": os.path.join(folder, "stored"),
            "download_dir": os.path.join(folder, "downloads"),
        }
        path = os.path.join(folder, "config.json")
        with open(path, "w", encoding="utf-8") as file:
            json.dump(settings, file)
        self._start("server", path)
        config = load_config("local lab", ["--config", path])
        self._wait_for_server(config)
        self._start("experiments.peer", path)
        return config

    def _start(self, module, config_path):
        self._processes.append(subprocess.Popen(
            [sys.executable, "-m", module, "--config", config_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def _wait_for_server(self, config):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                socket.create_connection((config.server_host, config.tcp_port), 1).close()
                return
            except OSError:
                time.sleep(0.1)
        raise TimeoutError("the local server did not start")

    def __exit__(self, *_):
        for process in reversed(self._processes):
            process.terminate()
            process.wait()
        self._folder.cleanup()


class BenchClient(ChatClient):
    """A logged-in client whose events are put in queues with their arrival time."""

    def __init__(self, config, user):
        self.delivered = queue.Queue()  # (time, msg_id)
        self.messages = queue.Queue()   # (time, body)
        super().__init__(config, self._record)
        self.connect()
        try:
            self.register(user, PASSWORD)
        except ProtocolError as error:
            if error.code != errors.CONFLICT:  # the account may exist already
                raise
        self.login(user, PASSWORD)

    def _record(self, kind, data):
        now = time.perf_counter()
        if kind == "delivered":
            self.delivered.put((now, data["msg_id"]))
        elif kind == "message":
            self.messages.put((now, data["body"]))

    def wait_for_peer(self, timeout=30):
        deadline = time.monotonic() + timeout
        while PEER not in self.online_users():
            if time.monotonic() > deadline:
                raise TimeoutError("start experiments.peer on the other host first")
            time.sleep(0.1)


def percentile(values, percent):
    """Nearest-rank percentile."""
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * percent // 100))
    return ordered[rank - 1]


def save_rows(label, name, rows):
    """Write results/<label>/<name>.csv."""
    folder = os.path.join("results", label)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name + ".csv")
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"saved {path}")
