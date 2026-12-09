#!/usr/bin/env python3
"""军棋对手棋谱采集器
从设备拉取 .sav 对局记录 → 解析双方布局 → 入库 SQLite
用法:
  python3 jq_collect.py --pull                 # 从 adb 拉取全部 .sav 并入库
  python3 jq_collect.py --dir saves/game       # 解析本地目录
  python3 jq_collect.py --my-layout 3,7,6,5,8,10,0,9,0,1,2,10,0,9,5,4,0,6,0,7,8,3,4,9,11,11,12,11,8,7
"""
import os,sys,sqlite3,glob,argparse,json,subprocess,re
DB=os.path.join(os.path.dirname(os.path.abspath(__file__)),"jq_layouts.db")
SAV_DIR="/data/user/0/com.cnvcs.junqi/files/saves/game"
NAMES={0:'空',1:'司令',2:'军长',3:'师长',4:'旅长',5:'团长',6:'营长',7:'连长',8:'排长',9:'工兵',10:'炸弹',11:'地雷',12:'军旗'}
DEFAULT_MY=[3,7,6,5,8,10,0,9,0,1,2,10,0,9,5,4,0,6,0,7,8,3,4,9,11,11,12,11,8,7]

def init_db():
    c=sqlite3.connect(DB)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS matches(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      file TEXT UNIQUE,
      ts TEXT, my_name TEXT, opp_name TEXT,
      my_score INTEGER, opp_score INTEGER,
      my_layout TEXT, opp_layout TEXT,
      raw_head TEXT
    );
    CREATE INDEX IF NOT EXISTS i_opp ON matches(opp_name);
    CREATE TABLE IF NOT EXISTS marks(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      opp_name TEXT, pos INTEGER, op TEXT, value INTEGER
    );
    """)
    return c

def gbk(bs):
    return bs.decode('gbk','ignore').replace('\x00','').strip()

def parse_sav(path):
    b=open(path,'rb').read()
    if len(b)<0x63: return None
    # 头部：05 起两个 "棋手 xxx\0" + 各 2 字节积分
    i=5; names=[]
    for _ in range(2):
        j=b.find(b'\x00',i)
        if j<0: return None
        names.append(gbk(b[i:j])); i=j+1
        if i+2>len(b): return None
        i+=2  # 积分
    if len(names)<2: return None
    seg1=b[0x27:0x27+30]; seg2=b[0x45:0x45+30]
    if len(seg1)<30 or len(seg2)<30: return None
    return {'names':names,'seg1':list(seg1),'seg2':list(seg2),'head':b[:0x27].hex()}

def decode(vals):
    """统一到 0..12：若出现 >12 则视为 +12 编码"""
    if max(vals)>12:
        return [ (v-12 if v>12 else 0) for v in vals ]
    return list(vals)

def pull_savs(outdir,dest="./saves/pulled",dev=None):
    """用 root 直接读取 /data 下的 .sav，逐文件写本地"""
    os.makedirs(dest,exist_ok=True)
    base=[os.environ.get("ADB","./sdk/platform-tools/adb")]+(["-s",dev] if dev else [])
    ls=subprocess.run(base+["shell",f"ls {SAV_DIR}"],capture_output=True,text=True).stdout.split()
    n=0
    for fn in ls:
        if not fn.endswith('.sav'): continue
        out=subprocess.run(base+["shell",f"cat '{SAV_DIR}/{fn}'"],capture_output=True).stdout
        if out:
            open(os.path.join(dest,fn),'wb').write(out); n+=1
    print(f"拉取 {n} 个 .sav → {dest}")
    return dest

SIGNATURE=None
def ingest(files,my_layout):
    c=init_db(); n=0
    for f in files:
        try: d=parse_sav(f)
        except Exception: continue
        if not d: continue
        s1,s2=decode(d['seg1']),decode(d['seg2'])
        # 判定哪段是我方：与 my_layout 匹配者
        if my_layout and s1==my_layout: my,opp=s1,s2
        elif my_layout and s2==my_layout: my,opp=s2,s1
        else: my,opp=s1,s2   # 无法判定时按文件顺序
        if SIGNATURE and (opp==SIGNATURE or my==SIGNATURE):
            continue          # 自己人（农场主之间的对局），丢弃
        fn=os.path.basename(f)
        ts=re.match(r'(\d{6})(\d{6})',fn)
        ts=f"20{ts.group(1)[:2]}-{ts.group(1)[2:4]}-{ts.group(1)[4:6]} {ts.group(2)[:2]}:{ts.group(2)[2:4]}:{ts.group(2)[4:6]}" if ts else ""
        try:
            c.execute("INSERT OR IGNORE INTO matches(file,ts,my_name,opp_name,my_score,opp_score,my_layout,opp_layout,raw_head) VALUES(?,?,?,?,?,?,?,?,?)",
                      (fn,ts,d['names'][1],d['names'][0],0,0,json.dumps(my),json.dumps(opp),d['head']))
            n+=c.total_changes>0
        except Exception as e: pass
    c.commit(); c.close(); return n

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--pull',action='store_true')
    ap.add_argument('--dir')
    ap.add_argument('--my-layout')
    ap.add_argument('--dev')
    ap.add_argument('--signature',help='农场签名布局(逗号分隔30个数)，双方任一等于它则丢弃')
    a=ap.parse_args()
    global SIGNATURE
    my=DEFAULT_MY
    if a.my_layout: my=[int(x) for x in a.my_layout.split(',')]
    if a.signature: SIGNATURE=[int(x) for x in a.signature.split(',')]
    d=a.dir
    if a.pull: d=pull_savs(SAV_DIR,'./saves/pulled',a.dev)
    if not d: d="./saves/game"
    files=sorted(glob.glob(os.path.join(d,"*.sav")))
    n=ingest(files,my)
    print(f"解析 {len(files)} 个文件，新增 {n} 条记录 → {DB}")

if __name__=="__main__": main()
