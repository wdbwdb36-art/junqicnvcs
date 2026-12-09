#!/usr/bin/env python3
"""farm_brain.py —— 军棋采集农场大脑
从代理日志中实时提取「结算帧(len=99)」，解析双方布局并入库。
不依赖 adb、不依赖 .sav 文件。

用法:
  python3 farm_brain.py --follow captures/mine.log          # 实时跟随
  python3 farm_brain.py --replay captures/auto.log          # 回放历史
  python3 farm_brain.py --follow captures/*.log             # 跟随多个
  python3 farm_brain.py --stats                             # 查看库状态
"""
import re,sys,os,json,sqlite3,time,glob,argparse
DB=os.path.join(os.path.dirname(os.path.abspath(__file__)),"jq_layouts.db")
NAMES={0:'空',1:'司令',2:'军长',3:'师长',4:'旅长',5:'团长',6:'营长',7:'连长',8:'排长',9:'工兵',10:'炸弹',11:'地雷',12:'军旗'}
LINE=re.compile(r'(\d\d:\d\d:\d\d) (C>S|S>C) cmd=0x([0-9a-f]{4}) len=(\d+) (?:plain|FULL)=([0-9a-f ]*)')

def init():
    c=sqlite3.connect(DB)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS matches(
      id INTEGER PRIMARY KEY AUTOINCREMENT, file TEXT UNIQUE, ts TEXT,
      my_name TEXT, opp_name TEXT, my_score INTEGER, opp_score INTEGER,
      my_layout TEXT, opp_layout TEXT, raw_head TEXT);
    CREATE INDEX IF NOT EXISTS i_opp ON matches(opp_name);
    CREATE TABLE IF NOT EXISTS marks(id INTEGER PRIMARY KEY AUTOINCREMENT,
      opp_name TEXT, pos INTEGER, op TEXT, value INTEGER);
    """)
    return c

def decode(v):
    return [ (x-12 if x>12 else 0) for x in v ] if max(v)>12 else list(v)

def parse_settle(b):
    """解析结算帧（len 100~200）：动态偏移，含两个昵称+积分+两段30字节布局"""
    try:
        if len(b)<100: return None
        i=5; out=[]
        for _ in range(2):
            j=b.find(b'\x00',i)
            if j<0 or j-i>20: return None
            nm=b[i:j].decode('gbk','ignore').strip()
            if '棋手' not in nm and len(nm)<3: return None
            i=j+1
            sc=b[i]|(b[i+1]<<8); i+=2
            out.append((nm,sc))
        i+=8                                   # 结果/步数等头部
        lay1=list(b[i:i+30]); lay2=list(b[i+30:i+60])
        if len(lay1)<30 or len(lay2)<30: return None
        d1,d2=decode(lay1),decode(lay2)
        # 合法性：25 个非零 + 恰 1 个军旗
        for d in (d1,d2):
            if sum(1 for v in d if v)>25 or d.count(12)!=1: return None
        return {'n1':out[0][0],'s1':out[0][1],'n2':out[1][0],'s2':out[1][1],
                'l1':d1,'l2':d2,'raw':b.hex()}
    except Exception:
        return None

def ingest(c,d,my_name,src,seen):
    key=(d['n1'],d['n2'],d['raw'][:40])
    if key in seen: return False
    seen.add(key)
    # 判定我方：按昵称
    if my_name and my_name in d['n1']: my,opp,ms,os_=d['l1'],d['l2'],d['s1'],d['s2']
    elif my_name and my_name in d['n2']: my,opp,ms,os_=d['l2'],d['l1'],d['s2'],d['s1']
    else: my,opp,ms,os_=d['l1'],d['l2'],d['s1'],d['s2']
    opp_name = d['n2'] if my_name and my_name in d['n1'] else d['n1']
    try:
        before=c.total_changes
        c.execute("INSERT OR IGNORE INTO matches(file,ts,my_name,opp_name,my_score,opp_score,my_layout,opp_layout,raw_head) VALUES(?,?,?,?,?,?,?,?,?)",
                  (f"frame:{d['raw'][:24]}:{time.time():.0f}",time.strftime("%Y-%m-%d %H:%M:%S"),
                   d['n1'] if my_name=='' else (d['n2'] if my_name in d['n1'] else d['n1']),
                   opp_name,ms,os_,json.dumps(my),json.dumps(opp),d['raw'][:0x27]))
        return c.total_changes>before
    except Exception:
        return False

def handle_line(c,line,my_name,seen,stat):
    m=LINE.search(line)
    if not m: return
    ts,dirn,cmd,ln,h=m.groups()
    if dirn!='S>C' or not (100<=int(ln)<=200): return
    if not h.strip(): return          # 密文（无 key）无法解析
    b=bytes.fromhex(h)
    if len(b)<0x63: return
    d=parse_settle(b)
    if not d:
        stat['bad']+=1; return
    if ingest(c,d,my_name,f"log@{ts}",seen):
        stat['ok']+=1
        print(f"[{time.strftime('%H:%M:%S')}] +1 局  {d['n1']}({d['s1']}) vs {d['n2']}({d['s2']})",flush=True)
    else:
        stat['dup']+=1

def replay(paths,my_name):
    c=init(); seen=set(); stat={'ok':0,'dup':0,'bad':0}
    for p in paths:
        try: lines=open(p,'rb').read().decode('utf-8','ignore').splitlines()
        except Exception: continue
        for ln in lines: handle_line(c,ln,my_name,seen,stat)
    c.commit(); c.close()
    print(f"回放完成: 新增 {stat['ok']} 重复 {stat['dup']} 异常 {stat['bad']}")

def follow(paths,my_name):
    c=init(); seen=set(); stat={'ok':0,'dup':0,'bad':0}
    files={p:open(p,'rb') for p in paths if os.path.exists(p)}
    for f in files.values(): f.seek(0,2)     # 从末尾开始
    print(f"跟随 {len(files)} 个日志… (Ctrl-C 停止)",flush=True)
    while True:
        grew=False
        for p,f in files.items():
            data=f.read()
            if not data: continue
            grew=True
            for ln in data.decode('utf-8','ignore').splitlines():
                handle_line(c,ln,my_name,seen,stat)
            c.commit()
        # 新出现的日志文件
        for p in paths:
            if p not in files and os.path.exists(p):
                files[p]=open(p,'rb'); print("新日志:",p,flush=True)
        if not grew: time.sleep(1.0)

def stats():
    c=init()
    tot=c.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    ppl=c.execute("SELECT COUNT(DISTINCT opp_name) FROM matches").fetchone()[0]
    daily=c.execute("SELECT substr(ts,1,10),COUNT(*) FROM matches GROUP BY 1 ORDER BY 1 DESC LIMIT 5").fetchall()
    print(f"总记录 {tot} 条，覆盖 {ppl} 名对手")
    for d,n in daily: print(f"  {d}: {n}")
    c.close()

# ---------- 设备驱动 ----------
import subprocess,threading
ADB=os.environ.get("ADB",os.path.abspath("./sdk/platform-tools/adb"))
def _sh(dev,*a,t=25):
    return subprocess.run([ADB,"-s",dev,"shell"]+list(a),capture_output=True,text=True,timeout=t).stdout
def _tap(dev,x,y): _sh(dev,"input","tap",str(x),str(y))
def _size(dev):
    try: return len(subprocess.run([ADB,"-s",dev,"exec-out","screencap","-p"],capture_output=True,timeout=25).stdout)
    except Exception: return 0
def drive(dev,my_name,logpath,rounds=999,wait_opp=120,wait_end=300):
    threading.Thread(target=follow,args=([logpath],my_name),daemon=True).start()
    for i in range(rounds):
        print(f"[{time.strftime('%H:%M:%S')}] 第{i+1}轮 进房",flush=True)
        _tap(dev,355,461); time.sleep(1.5)
        _tap(dev,170,820)
        t0=time.time(); ok=False
        while time.time()-t0<wait_opp:
            if _size(dev)>400000: ok=True; break
            time.sleep(2)
        if not ok:
            print(f"[{time.strftime('%H:%M:%S')}] 无对手，重试",flush=True); continue
        _tap(dev,615,455); time.sleep(0.4); _tap(dev,615,455)
        print(f"[{time.strftime('%H:%M:%S')}] 布局已交，等超时判负",flush=True)
        t0=time.time()
        while time.time()-t0<wait_end:
            s=_size(dev)
            if s<405000: break          # 回大厅/结算框 -> 本轮结束
            time.sleep(3)
        _tap(dev,360,825); time.sleep(0.5)
        _tap(dev,650,1170); time.sleep(1)
        print(f"[{time.strftime('%H:%M:%S')}] 第{i+1}轮结束（{int(time.time()-t0)}s）",flush=True)

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument('--follow',nargs='*')
    ap.add_argument('--replay',nargs='*')
    ap.add_argument('--stats',action='store_true')
    ap.add_argument('--my-name',default='',help='你小号的昵称关键字，如 83259')
    ap.add_argument('--drive',help='自动驱动该设备(如 emulator-5554)')
    ap.add_argument('--log',default='captures/brain.log',help='代理日志路径')
    ap.add_argument('--rounds',type=int,default=999)
    a=ap.parse_args()
    if a.stats: stats()
    elif a.drive:
        drive(a.drive,a.my_name,a.log,a.rounds)
    elif a.follow:
        paths=[]
        for g in a.follow: paths+=glob.glob(g)
        follow(paths or a.follow,a.my_name)
    elif a.replay:
        paths=[]
        for g in a.replay: paths+=glob.glob(g)
        replay(paths or a.replay,a.my_name)
    else:
        ap.print_help()
