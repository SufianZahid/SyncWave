"""Experiment 2b: Selective Repeat goodput with 0%, 5% and 10% packet loss.

Runs on loopback through lossy_proxy.py, which drops packets in both
directions. Between hosts, use tc netem and experiments.throughput instead.
"""

import os
import tempfile
import threading

from common import selective_repeat as sr
from common.crypto import sha256_file
from experiments.lab import RUNS, save_rows
from experiments.lossy_proxy import LossyProxy

SIZE = 1024 * 1024
LOSSES = (0.0, 0.05, 0.10)


def transfer(source, folder, loss, seed):
    conn_id = sr.transfer_id(str(seed))
    with sr.make_socket("127.0.0.1") as receive_sock, sr.make_socket("127.0.0.1") as send_sock:
        receiver = sr.Receiver(receive_sock, conn_id)

        def receive():
            receiver.receive_file(os.path.join(folder, "copy"), SIZE, sha256_file(source))
            receiver.linger()

        thread = threading.Thread(target=receive)
        thread.start()
        with LossyProxy(receive_sock.getsockname(), loss, seed=seed) as proxy:
            stats = sr.Sender(send_sock, proxy.address, conn_id).send_file(source, SIZE)
            thread.join()
    return stats


def main():
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        source = os.path.join(folder, "source")
        with open(source, "wb") as file:
            file.write(os.urandom(SIZE))
        for loss in LOSSES:
            for run in range(1, RUNS + 1):
                stats = transfer(source, folder, loss, seed=run)
                rows.append({"condition": "loopback_proxy", "loss_percent": round(loss * 100),
                             "run": run, "packets": stats.packets,
                             "retransmissions": stats.retransmissions, "hash_ok": stats.hash_ok,
                             "seconds": round(stats.seconds, 4),
                             "goodput_MBps": round(SIZE / stats.seconds / 1e6, 3)})
                print(rows[-1])
    save_rows("loopback", "udp_loss", rows)


if __name__ == "__main__":
    main()
