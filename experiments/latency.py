"""Experiment 1: message round-trip time.

One round trip = sender -> server -> peer (MSG) and peer -> server -> sender
(ACK "delivered").

    python -m experiments.latency --local
    python -m experiments.latency --config config.json --label router_loss5
"""

import statistics
import time

from experiments.lab import PEER, RUNS, BenchClient, LocalLab, parse_arguments, percentile, save_rows

MESSAGES = 200
BODY = "x" * 100


def round_trip_ms(client):
    started = time.perf_counter()
    msg_id = client.send_message(PEER, BODY)
    while True:
        arrived, delivered_id = client.delivered.get(timeout=30)
        if delivered_id == msg_id:
            return (arrived - started) * 1000


def measure(config, label):
    client = BenchClient(config, "bench_sender")
    client.wait_for_peer()
    rows = []
    for run in range(1, RUNS + 1):
        times = [round_trip_ms(client) for _ in range(MESSAGES)]
        rows.append({"condition": label, "run": run, "messages": MESSAGES,
                     "mean_ms": round(statistics.mean(times), 3),
                     "p95_ms": round(percentile(times, 95), 3)})
        print(rows[-1])
    client.close()
    save_rows(label, "latency", rows)


def main():
    args, config = parse_arguments("Message latency experiment")
    if args.local:
        with LocalLab() as config:
            measure(config, args.label)
    else:
        measure(config, args.label)


if __name__ == "__main__":
    main()
