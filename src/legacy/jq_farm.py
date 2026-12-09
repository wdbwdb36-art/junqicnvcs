#!/usr/bin/env python3
"""智能农场：带界面状态检测，避免盲点漂移"""
import subprocess,time,sys,os
os.environ.setdefault("HOME",os.path.abspath("home"))
ADB="./sdk/platform-tools/adb"
def sh(d,*a,t=30):
    return subprocess.run([ADB,"-s",d,"shell"]+list(a),capture_output=True,text=True,timeout=t).stdout
def tap(d,x,y): sh(d,"input","tap",str(x),str(y))
def log(*a): print(time.strftime("%H:%M:%S"),*a,flush=True)
def key(d,k="KEYCODE_BACK"): sh(d,"input","keyevent",k)
def size(d):
    try:
        out=subprocess.run([ADB,"-s",d,"exec-out","screencap","-p"],capture_output=True,timeout=30).stdout
        return len(out)
    except Exception: return 0
def st(d):
    s=size(d)
    if s>760000: return 'menu'
    if 425000<s<460000: return 'board'
    if 405000<s<425000: return 'board'
    if 380000<s<405000: return 'result'
    if 280000<s<320000: return 'lobby'   # 大厅或房间
    return f'other({s})'
def to_room(d,tries=6):
    for _ in range(tries):
        s=st(d)
        if s=='lobby':
            tap(d,355,461); time.sleep(3)
            if 280000<size(d)<310000: return True
        else:
            key(d); time.sleep(1)
    return 280000<size(d)<310000
def play_one(d):
    if not to_room(d): log(d,"进房失败"); return "room_fail"
    log(d,"已进房")
    tap(d,170,820); log(d,"点开始，等待对手")
    t0=time.time(); got=False
    while time.time()-t0<90:                # 最多等 90 秒对手
        if 400000<size(d)<470000: got=True; break
        time.sleep(2)
    if not got: log(d,"90秒无对手"); return "no_opponent"
    log(d,"对手已到，布阵")
    tap(d,270,455); time.sleep(1)           # 载入签名布局
    tap(d,615,455); time.sleep(2); log(d,"布局完成，开打")
    # 走子 10 步
    for k in range(10):
        tap(d,70,835); time.sleep(0.5); tap(d,70,570); time.sleep(0.5)
        if st(d)=='result': break
    log(d,"走子完毕，投降")
    tap(d,480,1170); time.sleep(1)         # 投降
    tap(d,205,720); time.sleep(2)          # 确认
    tap(d,360,825); time.sleep(1)          # 关闭结算
    return "ok"
if __name__=="__main__":
    n=int(sys.argv[1]) if len(sys.argv)>1 else 10
    devs=sys.argv[2:] or ["emulator-5554"]
    for i in range(n):
        for d in devs:
            r=play_one(d)
            print(f"[{time.strftime('%H:%M:%S')}] {d} 第{i+1}局 {r} state={st(d)}",flush=True)
