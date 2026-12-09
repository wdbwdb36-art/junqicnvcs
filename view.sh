#!/bin/bash
# 启动查询网页（读 ./data/farm.db）
cd "$(dirname "$0")"
mkdir -p logs
pkill -f "jq_view.py" 2>/dev/null; sleep 1
nohup .venv/bin/python src/jq_view.py >> logs/view.log 2>&1 &
sleep 2
echo "网页: http://127.0.0.1:8787"
tail -2 logs/view.log
