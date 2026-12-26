"""Experiment 3: latency and delivery with 1, 10, 20 and 30 active clients.

Every client sends messages at a fixed rate to the next client in the list.
All clients run in this one process, so its own CPU use is part of the result.
"""

import queue
import statistics
import threading
import time

from experiments.lab import RUNS, BenchClient, LocalLab, parse_arguments, percentile, save_rows

CLIENT_COUNTS = (1, 10, 20, 30)
MESSAGES = 15       # per client and run
INTERVAL = 0.2      # seconds between two messages of one client
GRACE = 5.0         # how long to wait for the last deliveries


def run_client(client, target, start_delay, times):
    time.sleep(start_delay)
    sent = {}
    for number in range(MESSAGES):
        started = time.perf_counter()
        sent[client.send_message(target, f"message {number}")] = started
        time.sleep(max(0, INTERVAL - (time.perf_counter() - started)))
    deadline = time.monotonic() + GRACE
    while sent and time.monotonic() < deadline:
        try:
            arrived, msg_id = client.delivered.get(timeout=0.5)
        except queue.Empty:
            continue
        if msg_id in sent:
            times.append((arrived - sent.pop(msg_id)) * 1000)


def one_run(clients):
    times = []
    threads = []
    for index, client in enumerate(clients):
        target = clients[(index + 1) % len(clients)].user
        start_delay = INTERVAL * index / len(clients)  # spread the load evenly
        threads.append(threading.Thread(target=run_client,
                                        args=(client, target, start_delay, times)))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return times


def measure(config, label):
    clients, rows = [], []
    for count in CLIENT_COUNTS:
        while len(clients) < count:
            clients.append(BenchClient(config, f"bench_{len(clients):02}"))
        for run in range(1, RUNS + 1):
            times = one_run(clients)
            rows.append({"condition": label, "clients": count, "run": run,
                         "mean_ms": round(statistics.mean(times), 3),
                         "p95_ms": round(percentile(times, 95), 3),
                         "delivered_percent": round(100 * len(times) / (count * MESSAGES), 2)})
            print(rows[-1])
    for client in clients:
        client.close()
    save_rows(label, "scalability", rows)


def main():
    args, config = parse_arguments("Scalability experiment")
    if args.local:
        with LocalLab() as config:
            measure(config, args.label)
    else:
        measure(config, args.label)


if __name__ == "__main__":
    main()
