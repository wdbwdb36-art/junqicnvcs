#!/usr/bin/env python3
"""军棋协议客户端（PC 直连，不依赖手机）
   python3 jq_bot.py --probe          登录一次，打印全部帧（用于学习 cmd 映射）
   python3 jq_bot.py --farm --n 10    批量：登录→出征→走棋→投降→收结算→入库
说明：客户端指令号(cmd) 每个会话由服务端随机化，故本脚本用「响应反推」：
     服务端下行 cmd 与客户端上行 cmd 稳定相差 0x100（实测 0x3eed/0x3fed、0x600d/0x610d…）
"""
import socket,struct,time,sys,argparse,json,os,sqlite3,threading,random
HOST=("JUNQI_SERVER_HOST",8500)
DB=os.path.join(os.path.dirname(os.path.abspath(__file__)),"jq_layouts.db")
NAMES={0:'空',1:'司令',2:'军长',3:'师长',4:'旅长',5:'团长',6:'营长',7:'连长',8:'排长',9:'工兵',10:'炸弹',11:'地雷',12:'军旗'}

class Cli:
    def __init__(self,timeout=10):
        self.s=socket.create_connection(HOST,timeout=timeout); self.s.settimeout(None)
        self.key=None; self.buf=b""; self.frames=[]
    def send(self,cmd,data=b"",encrypt=True):
        d=data
        if encrypt and self.key:
            d=bytes(b^self.key[i%4] for i,b in enumerate(data))
        self.s.sendall(struct.pack("<I",len(d)+2)+struct.pack("<H",cmd)+d)
    def recv_frame(self,timeout=6):
        self.s.settimeout(timeout)
        try:
            while True:
                while len(self.buf)>=4:
                    ln=struct.unpack_from("<I",self.buf,0)[0]
                    if ln>65535: self.buf=self.buf[4:]; continue
                    if len(self.buf)<4+ln: break
                    fr=self.buf[:4+ln]; self.buf=self.buf[4+ln:]
                    cmd=struct.unpack_from("<H",fr,4)[0]; data=fr[6:4+ln]
                    self._maybe_key(data)
                    plain=self.dec(data)
                    self.frames.append((cmd,data,plain))
                    return cmd,data,plain
                chunk=self.s.recv(65536)
                if not chunk: return None
                self.buf+=chunk
        except socket.timeout:
            return None
    def _maybe_key(self,data):
        if self.key is None and len(data)>=8:
            t=data[-8:]
            if t[:4]==t[4:]:
                self.key=t[:4]
    def dec(self,d):
        if not self.key: return d
        return bytes(b^self.key[i%4] for i,b in enumerate(d))
    def login(self):
        self.send(0x0001,bytes([0x9e,0x00,0x01]),encrypt=False)
        r=self.recv_frame(timeout=8)
        if not r: return False
        cmd,raw,plain=r
        self.login_reply=(cmd,raw)
        return True

def probe():
    c=Cli(); 
    if not c.login(): print("登录失败"); return
    cmd,raw=c.login_reply
    print(f"登录应答 cmd=0x{cmd:04x} len={len(raw)}")
    print("  payload:",raw.hex(' '))
    print("  ascii:",''.join(chr(b) if 32<=b<127 else '.' for b in raw))
    print("key =", c.key.hex(' ') if c.key else "未提取（key 由客户端在首个业务帧中自报）")
    t0=time.time()
    while time.time()-t0<8:
        r=c.recv_frame(timeout=3)
        if not r: break
        cmd,raw,plain=r
        print(f"cmd=0x{cmd:04x} len={len(raw)} plain={plain.hex(' ')[:80]}")
        try:
            s=plain.decode('gbk','ignore')
            if any('\u4e00'<=ch<='\u9fff' for ch in s): print("   GBK:",s[:40])
        except: pass

if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument('--probe',action='store_true'); ap.add_argument('--farm',action='store_true'); ap.add_argument('--n',type=int,default=5)
    a=ap.parse_args()
    if a.probe or not a.farm: probe()
