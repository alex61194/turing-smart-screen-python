#!/bin/bash
# Add host.docker.internal to WSL /etc/hosts pointing to Windows host
WIN_IP=$(ip route show default | awk '{print $3}')
echo "Windows host IP: $WIN_IP"
if [ -n "$WIN_IP" ]; then
    grep -q "host.docker.internal" /etc/hosts || echo "$WIN_IP host.docker.internal" >> /etc/hosts
    echo "Added to /etc/hosts"
    grep "host.docker.internal" /etc/hosts
fi
