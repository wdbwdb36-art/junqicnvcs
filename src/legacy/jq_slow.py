#!/usr/bin/env python3
"""超时流：进房→开始→完成布局→等超时判负→结算→下一轮（不走子）"""
import subprocess,time,sys,os
os.environ.setdefault("HOME",os.path.abspath("home"))
ADB="./sdk/platform-tools/adb"
def sh(d,*a,t=25): return subprocess.run([ADB,"-s",d,"shell"]+list(a),capture_output=True,text=True,timeout=t).stdout
def tap(d,x,y): sh(d,"input","tap",str(x),str(y))
def sz(d):
    try: return len(subprocess.run([ADB,"-s",d,"exec-out","screencap","-p"],capture_output=True,timeout=25).stdout)
    except Exception: return 0
def log(*a): print(time.strftime("%H:%M:%S"),*a,flush=True)
def round1(d,n):
    tap(d,355,461); time.sleep(0.2)          # 新手区-布局
    tap(d,170,820)                          # 开始
    log(d,f"#{n} 开始，等对手")
    t0=time.time(); ok=False
    while time.time()-t0<100:
        s=sz(d)
        if 400000<s<480000: ok=True; break
        if 280000<s<320000 and time.time()-t0>8: tap(d,170,820)   # 被踢回则重试
        time.sleep(0.2)
    if not ok: log(d,f"#{n} 无对手"); return False
    tap(d,615,455); time.sleep(0.15)          # 直接完成布局(默认布局)
    tap(d,615,455)
    log(d,f"#{n} 布局已交，等超时判负")
    t0=time.time()
    while time.time()-t0<300:
        s=sz(d)
        if 380000<s<406000: break           # 结算框
        time.sleep(1)
    tap(d,360,825); time.sleep(0.1)           # 关闭结算
    tap(d,650,1170); time.sleep(0.1)          # 离开
    log(d,f"#{n} 结束，用时 {int(time.time()-t0)}s")
    return True
if __name__=="__main__":
    n=int(sys.argv[1]) if len(sys.argv)>1 else 5
    devs=sys.argv[2:] or ["emulator-5554"]
    for i in range(n):
        for d in devs: round1(d,i+1)
