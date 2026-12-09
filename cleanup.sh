#!/bin/bash
# 一键清理
cd "$(dirname "$0")"
echo "--- 清理前 ---"
du -sh captures logs data 2>/dev/null
rm -f /tmp/v*.log /tmp/single*.log /tmp/farm*.log /tmp/dual*.log /tmp/debug*.log /tmp/multi.log /tmp/render*.png /tmp/r180.png 2>/dev/null
rm -rf /tmp/chromeprof 2>/dev/null
ls -t captures/*.log 2>/dev/null | tail -n +21 | xargs rm -f 2>/dev/null
ls -t logs/*.log 2>/dev/null | tail -n +11 | xargs rm -f 2>/dev/null
echo "--- 清理后 ---"
du -sh captures logs data 2>/dev/null
