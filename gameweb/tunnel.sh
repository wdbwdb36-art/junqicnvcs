#!/bin/bash
# 走 VPS 出口访问军棋服务器（本机 IP 被服务器限流时用）
# 用法: ./tunnel.sh [VPS_IP] [远端军棋端口 8500]
set -e
IP=${1:-VPS_HOST}
PORT=${2:-8500}
LPORT=${LPORT:-18500}
KEY=${KEY:-~/.ssh/YOUR_KEY}
pkill -f "L 127.0.0.1:$LPORT:" 2>/dev/null || true
sleep 0.6
nohup ssh -i "$KEY" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -N \
  -L 127.0.0.1:$LPORT:JUNQI_SERVER_HOST:$PORT root@$IP > logs/tunnel.log 2>&1 &
sleep 3
echo "隧道已起：127.0.0.1:$LPORT -> $IP -> JUNQI_SERVER_HOST:$PORT"
echo "启动服务：JQ_SERVER=127.0.0.1:$LPORT ./run.sh"
