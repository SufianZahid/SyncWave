# SyncWave

Chat and file sharing for a LAN, written in Python with raw sockets.
Semester project for CSC-332 Computer Networks, BNU, Fall 2026.

Author: Muhammad Sufian Zahid (F2024-0841)

- Accounts with challenge–response login; the password is never sent
- Private and group messages, delivery receipts, history, offline messages
- Files up to 100 MB through the server, checked with SHA-256
- Server discovery and online list over UDP
- Extension E1: direct file transfer between clients over TCP
- Extension E2: direct file transfer over UDP with Selective Repeat

## Run it

Python 3.10 or newer is needed. Server and client use only the standard library.

    git clone https://github.com/SufianZahid/SyncWave.git
    cd SyncWave
    cp config.example.json config.json

Set `server_host` in `config.json` to the server's address. Use `127.0.0.1` to
try everything on one computer, or `""` to find the server by broadcast.

    python -m server        # on the server
    python -m client        # on each client, in its own terminal

Every setting can also be given on the command line, for example
`python -m client --server-host 192.168.1.5`. On Windows, open the ports with
`network\windows_firewall.ps1`.

## Client commands

| Command | Action |
|---|---|
| `/register <user>`, `/login <user>` | create an account, log in |
| `/msg <user> <text>` | private message |
| `/group create\|join\|leave <group>` | manage a group |
| `/group send <group> <text>` | group message |
| `/history <user\|#group> [n]` | last n messages |
| `/online` | who is online |
| `/send <user\|#group> <file>` | file through the server |
| `/p2p <user> <file>` | file directly over TCP (E1) |
| `/udp <user> <file>` | file directly over UDP (E2) |

Received files are saved in `downloads/`.

## Tests and experiments

    pip install -r requirements.txt
    python -m pytest -q
    python -m experiments.latency --local
    python -m experiments.throughput --local
    python -m experiments.udp_loss
    python -m experiments.scalability --local
    python -m experiments.plot_results

`--local` measures on one computer. The files in `results/loopback/` come from
such runs, so they do not show the behaviour of a real network.

## Folders

| Folder | Content |
|---|---|
| `server/`, `client/` | the two programs |
| `common/` | framing, configuration, hashing, validation, Selective Repeat |
| `experiments/` | measurement scripts, graphs, lossy UDP proxy |
| `network/` | router, packet loss and firewall scripts |
| `tests/` | automated tests |
| `captures/` | Wireshark captures with [notes](captures/README.md) |
| `docs/` | [protocol](docs/protocol.md), [lab set-up](docs/network-setup.md), [test plan](docs/test-plan.md) |
