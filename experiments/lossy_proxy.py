"""UDP proxy that drops and delays packets, for tests without tc netem.

    sender  <-->  proxy  <-->  receiver

Run it by hand:
    python -m experiments.lossy_proxy --listen-port 6000 \
        --target-host 127.0.0.1 --target-port 6001 --loss 0.05
"""

import argparse
import random
import socket
import threading
import time

BUFFER = 1024 * 1024


class LossyProxy:
    def __init__(self, target, loss=0.0, delay=0.0, listen=("127.0.0.1", 0), seed=None):
        self._target = target
        self._loss = loss
        self._delay = delay
        self._random = random.Random(seed)  # a fixed seed makes a run repeatable
        self._client = None                 # learned from the first packet
        self._running = True
        self.forwarded = 0
        self.dropped = 0
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, BUFFER)
        self._sock.bind(listen)
        self._sock.settimeout(0.2)
        self.address = self._sock.getsockname()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._running = False
        self._thread.join()
        self._sock.close()

    def _run(self):
        while self._running:
            try:
                data, source = self._sock.recvfrom(65535)
            except (TimeoutError, ConnectionResetError):
                continue
            if source == self._target:
                destination = self._client
            else:
                self._client = source
                destination = self._target
            self._forward(data, destination)

    def _forward(self, data, destination):
        if destination is None or self._random.random() < self._loss:
            self.dropped += 1
            return
        self.forwarded += 1
        if self._delay:
            threading.Timer(self._delay, self._send, (data, destination)).start()
        else:
            self._send(data, destination)

    def _send(self, data, destination):
        try:
            self._sock.sendto(data, destination)
        except OSError:
            pass  # the proxy was closed while a delayed packet waited


def main():
    parser = argparse.ArgumentParser(description="UDP proxy with packet loss and delay")
    parser.add_argument("--listen-host", default="0.0.0.0")
    parser.add_argument("--listen-port", type=int, required=True)
    parser.add_argument("--target-host", required=True)
    parser.add_argument("--target-port", type=int, required=True)
    parser.add_argument("--loss", type=float, default=0.0, help="probability, 0.05 = 5%%")
    parser.add_argument("--delay-ms", type=float, default=0.0)
    args = parser.parse_args()
    target = (socket.gethostbyname(args.target_host), args.target_port)
    proxy = LossyProxy(target, args.loss, args.delay_ms / 1000,
                       (args.listen_host, args.listen_port))
    with proxy:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print(f"forwarded {proxy.forwarded}, dropped {proxy.dropped}")


if __name__ == "__main__":
    main()
