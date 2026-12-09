#!/bin/bash
# 启动采集：日志落 ./logs/，代码在 ./src/，数据库 ./data/farm.db
cd "$(dirname "$0")"
export HOME=$PWD/home
N=${1:-10}; PRE=${2:-6}
mkdir -p logs
LOG=logs/$(date +%m%d_%H%M)_farm.log
find logs -name '*.log' -size +5M -exec sh -c 'mv "$1" "$1.old" && : > "$1"' _ {} \; 2>/dev/null
echo "日志: $LOG"
STAGGER=${3:-10} .venv/bin/python -u src/farm_v2.py --n "$N" --pre "$PRE" --rounds "${4:-1}" --db data/farm.db 2>&1 | tee -a "$LOG"
