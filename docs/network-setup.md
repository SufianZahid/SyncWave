# Two-subnet lab

```
 Server 10.1.1.10 ─┐                                   ┌─ Client B 10.1.1.70
                   ├─ LAN-1 ── 10.1.1.1 Router 10.1.1.65 ── LAN-2 ─┤
 Client A 10.1.1.11┘  /27                          /26  └─ Client C 10.1.1.71
```

| Host | Address | Gateway |
|---|---|---|
| Server | 10.1.1.10/27 | 10.1.1.1 |
| Client A | 10.1.1.11/27 | 10.1.1.1 |
| Client B | 10.1.1.70/26 | 10.1.1.65 |
| Client C | 10.1.1.71/26 | 10.1.1.65 |

## Steps

1. Create the VMs. Put server and Client A on one internal network, and Clients
   B and C on another. The router VM has one adapter in each.
2. Router: find the interface names with `ip -brief link`, then

       sudo sh network/router_setup.sh <LAN-1 interface> <LAN-2 interface>

3. Linux host, for example the server:

       sudo ip addr replace 10.1.1.10/27 dev <interface>
       sudo ip link set <interface> up
       sudo ip route replace default via 10.1.1.1

   Windows host, for example Client B, in PowerShell as Administrator:

       New-NetIPAddress -InterfaceAlias "<name>" -IPAddress 10.1.1.70 -PrefixLength 26 -DefaultGateway 10.1.1.65
       .\network\windows_firewall.ps1

4. Copy `config.example.json` to `config.json` on every host. In LAN-2,
   `server_host` must be set because the router does not forward broadcasts. In
   LAN-1 it can be `""` to test discovery by broadcast.
5. Check before starting SyncWave:

   | Check | Expected |
   |---|---|
   | `ping 10.1.1.10` from Client B | replies |
   | `traceroute -n 10.1.1.10` (Windows: `tracert -d`) from Client B | 2 hops: 10.1.1.65, then 10.1.1.10 |
   | `ip route` / `route print` | default route to the own gateway |
   | `ip neigh` / `arp -a` on Client B | the MAC of 10.1.1.65, none for 10.1.1.10 |

## Experiments in the lab

Start the server. Start the peer on the receiving host, then an experiment on
the sending host with a label for the condition:

    python -m experiments.peer
    python -m experiments.latency --label same_subnet
    python -m experiments.throughput --label same_subnet
    python -m experiments.scalability --label same_subnet

| Label | Peer on | Sender on | Router |
|---|---|---|---|
| `same_subnet` | server host | Client A | no loss |
| `router_loss0` | Client B | Client A | no loss |
| `router_loss5` | Client B | Client A | `sudo sh network/netem.sh set <if1> <if2> 5` |
| `router_loss10` | Client B | Client A | `sudo sh network/netem.sh set <if1> <if2> 10` |

Afterwards run `sudo sh network/netem.sh clear <if1> <if2>`. Copy the `results/`
folders to one computer and run `python -m experiments.plot_results`.

netem drops packets as they leave each router interface, so the loss applies
once per direction.

## Wireshark captures

| File | Capture on | Do this | Filter | Shows |
|---|---|---|---|---|
| `01_discovery` | Client A | start the client with `server_host` `""` | `udp.port == 5052` | broadcast DISCOVER, unicast ANNOUNCE |
| `02_login` | Client A | `/login` | `tcp.port == 5050` | handshake, 4-byte length, nonce and proof, no password |
| `03_router_hop` | router, both interfaces | send a message from B | `tcp.port == 5050` | same IPs, different MACs, TTL one lower |
| `04_arp` | Client B | clear the ARP cache, then ping the server | `arp` | request for the gateway, not the server |
| `05_p2p` | server | `/p2p` from A to B | `tcp.port == 5053 or tcp.port == 5051` | no file data at the server |
| `06_udp_loss` | sender | `/udp` with 5% loss on the router | `udp.port == 5053` | the same sequence number sent twice |

The sequence number is in bytes 11–14 of the UDP payload (counted from 0).
