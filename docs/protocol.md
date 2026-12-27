# SyncWave Protocol (SWP v1)

## Transport

| Channel | Transport | Used for |
|---|---|---|
| Control | TCP `tcp_port` | login, messages, groups, history, file offers |
| File | TCP `file_port` | one upload or download per connection |
| Presence | UDP `udp_port` | discovery, heartbeats, online list |
| Peer | TCP or UDP `p2p_port` | direct transfers between clients (E1, E2) |

## Framing

Every TCP message is a 4-byte big-endian length followed by one JSON object
(UTF-8, at most 65,536 bytes) with a string field `type`. On the file and peer
channels, the raw file bytes follow a header message; their number is the `size`
that was agreed before. A UDP message is one JSON object per datagram.

A client may add an integer `req_id` to a request. The server copies it into the
reply, so replies can be matched to requests. Messages without `req_id` were not
requested, for example an incoming `MSG`.

## Control messages

C = client, S = server.

| Type | Direction | Fields |
|---|---|---|
| `REGISTER` | C→S | `user`, `salt` (16 bytes hex), `key` (32 bytes hex) |
| `REGISTER_OK` | S→C | `user` |
| `LOGIN_REQ` | C→S | `user` |
| `CHALLENGE` | S→C | `salt`, `nonce` |
| `LOGIN` | C→S | `user`, `proof` |
| `AUTH_OK` | S→C | `user`, `token` (used in heartbeats) |
| `SYNC` | S→C | `messages`, `files`: how many stored items follow |
| `MSG` | C→S | `msg_id`, `to` (user or `#group`), `body` (1–2000 characters) |
| `MSG` | S→C | also `id`, `from`, `ts` (server time) |
| `ACK` | S→C | `msg_id`, `status`: `stored`, or `delivered` with `user` |
| `ACK` | C→S | `msg_id`: the client has the message |
| `GROUP` | C→S | `action` (`create`, `join`, `leave`), `group` |
| `GROUP` | S→C | also `members` |
| `HISTORY_REQ` | C→S | `peer` (user or `#group`), `limit` (1–50), optional `before_id` |
| `HISTORY_RESP` | S→C | `peer`, `messages` (oldest first; cut to fit one frame) |
| `FILE_OFFER` | C→S | `to`, `name`, `size`, `sha256` |
| `FILE_OK` | S→C | `xfer_id`, `token` for the upload |
| `FILE_NOTICE` | S→C | `xfer_id`, `from`, `to`, `name`, `size`, `sha256`, `token` for the download |
| `P2P_REQUEST` | C→S | `to`, `transport` (`tcp`, `udp`), `name`, `size`, `sha256` |
| `PEER_INTRO` | S→receiver | `role`=`receiver`, `xfer_id`, `token`, `from`, `transport`, file fields |
| `PEER_READY` | receiver→S | `xfer_id`, `port` it listens on |
| `PEER_INTRO` | S→sender | `role`=`sender`, `xfer_id`, `token`, `host`, `port` |
| `ERROR` | S→C | `code`, `reason` |

User and group names are 3–20 characters from `a-z`, `0-9` and `_`.

## File channel

| Type | Direction | Fields |
|---|---|---|
| `FILE_PUT` | sender→ | `xfer_id`, `token`, then the raw bytes |
| `FILE_GET` | C→S | `xfer_id`, `token` |
| `FILE_DATA` | S→C | `xfer_id`, `size`, then the raw bytes |
| `FILE_DONE` | receiver→ | `xfer_id`, `status`: `OK` or `422` |

`FILE_PUT` works the same way towards the server and towards a peer.

## UDP messages

| Type | Direction | Fields |
|---|---|---|
| `DISCOVER` | C→S | none; broadcast, or unicast to `server_host` |
| `ANNOUNCE` | S→C | `tcp_port`, `file_port` |
| `HEARTBEAT` | C→S | `user`, `token`, `seq`; every 5 s |
| `PRESENCE` | S→C | `seq`, `users`; after a change and every 5 s |

A user is offline after 15 s without a heartbeat or when the TCP connection
ends. Datagrams with an old `seq` are ignored.

## Error codes

| Code | Meaning |
|---|---|
| 400 | malformed frame, field or request |
| 401 | login failed, or not logged in |
| 403 | not a group member, or wrong transfer token |
| 404 | unknown user or group, or peer not online |
| 409 | name or `msg_id` already used |
| 413 | frame or file too large; after a large frame the connection is closed |
| 422 | SHA-256 of the received file is different |
| 429 | five wrong passwords within 60 s |
| 500 | unexpected server error |
| 503 | the server already has `max_clients` connections |

403, 409, 500 and 503, and the types `REGISTER_OK`, `SYNC`, `FILE_DATA`,
`P2P_REQUEST`, `PEER_INTRO` and `PEER_READY`, are additions to Table 1 and the
error list in section 4 of the proposal.

## States of a control connection

```mermaid
stateDiagram-v2
    [*] --> Connected: TCP accept
    Connected --> Connected: REGISTER
    Connected --> Challenged: LOGIN_REQ / CHALLENGE
    Challenged --> LoggedIn: LOGIN with correct proof / AUTH_OK, SYNC
    Challenged --> Connected: LOGIN with wrong proof / ERROR 401
    LoggedIn --> LoggedIn: MSG, GROUP, HISTORY_REQ, FILE_OFFER, P2P_REQUEST
    Connected --> [*]: 120 s without login
    LoggedIn --> [*]: closed, or the user logs in elsewhere
```

## Login

```
key   = PBKDF2-HMAC-SHA256(password, salt, 200,000 rounds)
proof = HMAC-SHA256(key, nonce)
```

The password is never sent. Each nonce works once, so a recorded `LOGIN` cannot
be replayed. Unknown users also get a challenge, so names cannot be probed here.

## Delivery

The server stores a message and queues it for each recipient before it confirms
`stored`. It removes the queue entry when that recipient sends `ACK`. Entries
that are left are sent again after the next login. The client ignores a repeated
`msg_id`.

## Selective Repeat (E2)

Header, 15 bytes, network byte order:

| Field | Bytes | Meaning |
|---|---|---|
| magic | 2 | `SR` |
| type | 1 | 1 DATA, 2 ACK, 3 FIN, 4 FIN_ACK |
| transfer id | 8 | first 8 bytes of SHA-256(token) |
| sequence number | 4 | counts packets, starts at 0 |

- DATA carries at most 1400 bytes; the window is 64 packets.
- Every packet has its own timer. Timeout = SRTT + 4·RTTVAR, between 30 ms and
  1 s, doubled after each resend of the same packet. Resent packets give no RTT
  sample (Karn's rule).
- The receiver acknowledges each packet, buffers packets inside the window and
  acknowledges old packets again.
- After all ACKs, the sender sends FIN. FIN_ACK carries 1 if the SHA-256 is
  correct, otherwise 0. The receiver answers repeated FINs for 2 s.
- A side gives up after 10 s without packets.

## Known limits

- There is no TLS. Someone who can capture traffic can read messages and files,
  and the key sent in `REGISTER` is enough to log in as that user.
- Selective Repeat has flow control by a fixed window but no congestion control.
- Behind NAT a direct transfer fails; the client then uses the server.
