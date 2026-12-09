#!/usr/bin/env python3
"""多开采集：间隔 10 秒逐个释放，各自跑完整局并入库"""
import os,sys,threading,time
sys.path.insert(0,'.')
os.environ.setdefault("PRE_LAYOUT","45")
from junqi_farm_pc import play_one

N=int(sys.argv[1]) if len(sys.argv)>1 else 10
DB=sys.argv[2] if len(sys.argv)>2 else "farm.db"
rows=[]; lock=threading.Lock()

def worker(i):
    os.environ["FARM_NICK"]="玩家 %05d"%(88800+i)
    try:
        r=play_one(DB, verbose=True)
        with lock: rows.append((i,r))
    except Exception as e:
        with lock: rows.append((i,{"err":str(e)}))

ths=[]
for i in range(N):
    os.environ["FARM_NICK"]="玩家 %05d"%(88800+i)
    t=threading.Thread(target=worker,args=(i,),daemon=True)
    t.start(); ths.append(t)
    print(f"⏳ 释放 {i+1}/{N} (玩家 {88800+i})", flush=True)
    if i<N-1: time.sleep(10)

for t in ths: t.join()
print("\n=== 汇总")
for i,r in sorted(rows):
    print(f"  玩家 {88800+i}: {r}")
