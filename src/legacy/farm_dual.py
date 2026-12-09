#!/usr/bin/env python3
"""两个脚本互相匹配：都布阵 → 对局开始 → 超时判负 → 结算入库"""
import os,sys,threading,time
sys.path.insert(0,'.')
os.environ.setdefault("PRE_LAYOUT","40")
from junqi_farm_pc import play_one
N=int(sys.argv[1]) if len(sys.argv)>1 else 2
res=[]; lock=threading.Lock()
def w(i):
    os.environ["FARM_NICK"]="玩家 %05d"%(88800+i)
    try:
        r=play_one("farm.db", verbose=True)
        with lock: res.append((i,r))
    except Exception as e:
        with lock: res.append((i,{"err":str(e)}))
ths=[]
for i in range(N):
    t=threading.Thread(target=w,args=(i,),daemon=True); t.start(); ths.append(t)
    print(f"⏳ 释放 玩家 {88800+i}", flush=True)
    if i<N-1: time.sleep(8)
for t in ths: t.join()
print("\n=== 汇总")
for i,r in sorted(res): print(f"  888{i:02d}: {r}")
