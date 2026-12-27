# Wireshark captures

Taken on 27 December 2026 with Wireshark 5.0.1 on one computer (loopback), with
two test accounts and a random 100,000-byte file. They show the protocol, not a
real network: there are no ARP packets, router hops or real MAC addresses here.

| File | Look at | What it shows |
|---|---|---|
| `01_discovery_presence_udp` | frames 1–2 | DISCOVER and ANNOUNCE |
| | frames 3–4 | HEARTBEAT and the PRESENCE list |
| `02_control_login_chat` | frames 1–3 | TCP three-way handshake |
| | frame 4 | REGISTER; the first 4 payload bytes are the length |
| | frames 8, 10, 12, 14 | LOGIN_REQ, CHALLENGE, LOGIN, AUTH_OK; no password |
| | frames 35, 37, 39, 43 | MSG, ACK stored, MSG to the receiver, ACK delivered |
| | frames 45, 47, 49 | FILE_OFFER, FILE_OK, FILE_NOTICE |
| | frames 51, 53, 55, 57 | P2P_REQUEST, PEER_INTRO, PEER_READY, PEER_INTRO |
| `03_relay_file_channel` | frames 4, 11 | upload: FILE_PUT, FILE_DONE |
| | frames 20, 22, 29 | download: FILE_GET, FILE_DATA, FILE_DONE |
| `04_p2p_tcp` | frames 4, 11 | E1: the file goes to port 5053, not to the server |
| `05_p2p_udp` | frames 145–146 | E2: FIN and FIN_ACK; the last byte 01 means the hash is correct |
| `06_udp_loss` | frames 16 and 258 | E2 with 5% loss: packet 9 is sent again after about 200 ms |

`06_udp_loss` was recorded between the sender (or receiver) and
`experiments/lossy_proxy.py` on port 5061. It has 72 data packets, and 16
packets were resent.

## Ports and filters

| Port | Use | Display filter |
|---|---|---|
| 5050 | control | `tcp.port == 5050` |
| 5051 | server file channel | `tcp.port == 5051` |
| 5052 | discovery and presence | `udp.port == 5052` |
| 5053 | peer to peer | `tcp.port == 5053 or udp.port == 5053` |

To read the messages, right-click a packet and choose Follow, then TCP Stream.
In the UDP file packets, byte 2 of the payload is the type and bytes 11–14 are
the sequence number.
