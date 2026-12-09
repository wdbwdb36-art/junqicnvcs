#!/bin/bash
# 冒烟测试：起服务 → 游客登录 → 进区 → 开始 → 打印状态
cd "$(dirname "$0")"
PORT=${PORT:-8790}
[ -z "$GAMEWEB_RUNNING" ] && ./run.sh >/dev/null 2>&1 && sleep 1
B="http://127.0.0.1:$PORT"
SID=$(curl -s "$B/api/login" -H 'Content-Type: application/json' \
      -d "{\"guest\":true,\"nick\":\"玩家 6$RANDOM\"}" | python3 -c 'import json,sys;print(json.load(sys.stdin).get("sid",""))')
echo "sid=$SID"
for i in $(seq 1 12); do
  P=$(curl -s "$B/api/state?sid=$SID" | python3 -c 'import json,sys;print(json.load(sys.stdin)["state"]["phase"])')
  [ "$P" = "lobby" ] || [ "$P" = "error" ] && break
  sleep 0.5
done
echo "phase=$P"
curl -s "$B/api/cmd" -H 'Content-Type: application/json' -d "{\"sid\":\"$SID\",\"op\":\"enter\"}" >/dev/null; sleep 0.8
curl -s "$B/api/cmd" -H 'Content-Type: application/json' -d "{\"sid\":\"$SID\",\"op\":\"start\"}" >/dev/null
sleep 3
curl -s "$B/api/state?sid=$SID" | python3 -c '
import json,sys
s=json.load(sys.stdin)["state"]
print("phase=%s team=%s nick=%s players=%d"%(s["phase"],s["team"],s["nick"],len(s["players"])))
for l in s["logs"][-6:]: print(" ",l["level"],l["msg"])'
