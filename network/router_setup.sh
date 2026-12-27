#!/bin/sh
# Linux router VM between LAN-1 (10.1.1.0/27) and LAN-2 (10.1.1.64/26).
#
#   sudo ./router_setup.sh <LAN-1 interface> <LAN-2 interface>
#
# The settings are lost at reboot, so run it again after each start.
set -eu

if [ $# -ne 2 ]; then
    echo "usage: $0 <LAN-1 interface> <LAN-2 interface>" >&2
    exit 1
fi

ip addr replace 10.1.1.1/27 dev "$1"
ip addr replace 10.1.1.65/26 dev "$2"
ip link set "$1" up
ip link set "$2" up
sysctl -w net.ipv4.ip_forward=1

ip -brief addr
ip route
