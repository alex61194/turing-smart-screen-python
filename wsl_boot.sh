#!/bin/bash
# Add Windows host as host.docker.internal
WIN_IP=$(/sbin/ip route show default | awk '{print $3}')
if [ -n "$WIN_IP" ] && ! grep -q "host.docker.internal" /etc/hosts; then
    echo "$WIN_IP host.docker.internal" >> /etc/hosts
fi
