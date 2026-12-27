#!/bin/sh
# Packet loss and delay on the router, in both directions.
#
#   sudo ./netem.sh set <if1> <if2> <loss %> [delay ms]
#   sudo ./netem.sh clear <if1> <if2>
set -eu

usage() {
    echo "usage: $0 set <if1> <if2> <loss %> [delay ms] | clear <if1> <if2>" >&2
    exit 1
}

[ $# -ge 3 ] || usage
action=$1; if1=$2; if2=$3

for dev in "$if1" "$if2"; do
    case $action in
        set)
            [ $# -ge 4 ] || usage
            tc qdisc replace dev "$dev" root netem loss "$4%" delay "${5:-0}ms" ;;
        clear)
            tc qdisc del dev "$dev" root 2>/dev/null || true ;;
        *) usage ;;
    esac
    tc qdisc show dev "$dev"
done
