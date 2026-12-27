# Test plan

Automated tests run with `python -m pytest -q`. They start a real server and
real clients on loopback.

| ID | Input | Expected result | Test |
|---|---|---|---|
| F1 | wrong password, unknown user, name taken | 401, 401, 409 | `test_chat.py` |
| F2 | six wrong logins | the sixth gets 429 | `test_chat.py` |
| F3 | private message, also Urdu and emoji | arrives unchanged, sender sees `delivered` | `test_chat.py` |
| F4 | three messages to an offline user | arrive once, in order, after login | `test_chat.py` |
| F5 | group message; a non-member tries to send or read | members only; 403 | `test_chat.py` |
| F6 | history in pages; very long history | correct order; fits one frame | `test_chat.py` |
| F7 | heartbeats stop | user disappears from the online list | `test_chat.py` |
| F8 | 1 MB file by relay, P2P and UDP | identical copy; nothing stored on the server for P2P and UDP | `test_files.py` |
| F9 | the peer cannot be reached | automatic relay through the server | `test_files.py` |
| F10 | file for an offline user and for a group | arrives after login; every member gets it | `test_files.py` |
| R1 | malformed JSON, wrong field types | 400, connection stays usable | `test_robustness.py` |
| R2 | frame over 64 KB; file over the limit | 413 | `test_robustness.py`, `test_files.py` |
| R3 | wrong SHA-256 | 422, file deleted, receiver not notified | `test_files.py` |
| R4 | wrong transfer token | 403 | `test_robustness.py` |
| R5 | disconnect in the middle of a frame | server keeps working | `test_robustness.py` |
| R6 | more connections than `max_clients` | 503 | `test_robustness.py` |
| R7 | 30 clients log in and use one group | everyone gets the message | `test_robustness.py` |
| U1 | UDP transfer with 0, 5, 10 and 30% loss | identical file, packets resent | `test_selective_repeat.py` |
| U2 | framing, hashing, login proof, names | see the test names | `test_common.py` |

## By hand, in the two-subnet lab

| ID | Input | Expected result | Result |
|---|---|---|---|
| L1 | ping and traceroute across the router | 2 hops | not run yet |
| L2 | discovery by broadcast in LAN-1 | server found | not run yet |
| L3 | discovery by unicast from LAN-2 | server found | not run yet |
| L4 | login and chat between LAN-1 and LAN-2 | works | not run yet |
| L5 | `/p2p` across the router | no file data at the server | not run yet |
| L6 | `/udp` with 5% and 10% netem loss | SHA-256 OK, packets resent | not run yet |
| L7 | receiver's P2P port blocked by a firewall | falls back to relay | not run yet |
| L8 | unplug the cable during an upload | partial file is deleted on the server | not run yet |
