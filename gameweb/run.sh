#!/bin/bash
# 启动 gameweb：网页军棋（流量经本服务转发到军棋服务器）
cd "$(dirname "$0")"
PORT=${PORT:-8790}
HOST=${HOST:-127.0.0.1}
mkdir -p logs
pkill -f "gameweb/server.py" 2>/dev/null
sleep 0.5
nohup python3 server.py >> logs/gameweb.log 2>&1 &
sleep 1.2
echo "网页: http://$HOST:$PORT/"
tail -3 logs/gameweb.log
