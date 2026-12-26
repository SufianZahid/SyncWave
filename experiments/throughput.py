"""Experiment 2: file goodput by relay, P2P over TCP (E1) and over UDP (E2).

The time runs from the start of send() until the peer reports that the file
is saved and its SHA-256 is correct, so it includes hashing and set-up.
"""

import os
import tempfile
import time

from experiments.lab import PEER, RUNS, BenchClient, LocalLab, parse_arguments, save_rows

SIZES = {"100KB": 100 * 1024, "1MB": 1024 * 1024, "10MB": 10 * 1024 * 1024}
MODES = ("relay", "tcp", "udp")


def transfer_seconds(client, path, mode):
    """Return the seconds one transfer took and the mode that was really used."""
    started = time.perf_counter()
    used_mode = client.transfers.send(PEER, path, mode)
    arrived, _ = client.messages.get(timeout=120)
    return arrived - started, used_mode


def measure(config, label):
    client = BenchClient(config, "bench_sender")
    client.wait_for_peer()
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for size_name, size in SIZES.items():
            path = os.path.join(folder, size_name + ".bin")
            with open(path, "wb") as file:
                file.write(os.urandom(size))
            for mode in MODES:
                for run in range(1, RUNS + 1):
                    seconds, used_mode = transfer_seconds(client, path, mode)
                    rows.append({"condition": label, "size": size_name, "mode": mode,
                                 "used_mode": used_mode, "run": run,
                                 "seconds": round(seconds, 4),
                                 "goodput_MBps": round(size / seconds / 1e6, 3)})
                    print(rows[-1])
    client.close()
    save_rows(label, "throughput", rows)


def main():
    args, config = parse_arguments("File throughput experiment")
    if args.local:
        with LocalLab() as config:
            measure(config, args.label)
    else:
        measure(config, args.label)


if __name__ == "__main__":
    main()
