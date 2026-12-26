"""The other side of an experiment: run it on the receiving host.

It acknowledges messages (every client does) and reports each received file
with a chat message, so the sender can measure the complete transfer.
"""

import time

from common.config import load_config
from experiments.lab import PEER, BenchClient


class PeerClient(BenchClient):
    def _record(self, kind, data):
        if kind == "file_received":
            self.transfers._jobs.put((self.send_message, (data["from"], f"received {data['name']}")))


def main():
    client = PeerClient(load_config("SyncWave experiment peer"), PEER)
    print("peer is ready, stop it with Ctrl+C")
    try:
        while client.connected:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    client.close()


if __name__ == "__main__":
    main()
