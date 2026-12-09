#!/bin/bash
# V1 部署脚本：把网页服务 + 数据库推到 VPS，跑在 8360
# 用法: ./deploy.sh [IP] [PORT]
set -e
IP=${1:-VPS_HOST}
PORT=${2:-8360}
KEY=${KEY:-~/.ssh/YOUR_KEY}
DIR=/root/jq

echo "=== 部署到 $IP:$PORT ==="

SSH="ssh -i $KEY -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=15 root@$IP"
SCP="scp -i $KEY -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"

# 1. 建目录
$SSH "mkdir -p $DIR/src $DIR/data $DIR/logs"

# 2. 上传代码和数据
$SCP src/jq_view.py  root@$IP:$DIR/src/
$SCP src/farm_v2.py  root@$IP:$DIR/src/
$SCP data/farm.db    root@$IP:$DIR/data/

# 3. 启动服务（监听 8360）
$SSH "cd $DIR && pkill -f jq_view 2>/dev/null || true; sleep 1; \
      PORT=$PORT nohup python3 src/jq_view.py > logs/view.log 2>&1 & sleep 2; \
      echo 'PID:' \$!; tail -3 logs/view.log"

echo "=== 完成 ==="
echo "访问: http://$IP:$PORT/      布局查询"
echo "      http://$IP:$PORT/logs  实时日志"
