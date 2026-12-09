#!/usr/bin/env python3
"""军棋联网中间人：解密/篡改/注入
协议: [u32 len][u16 cmd 明文][data]; data明文 = data密文 XOR 4字节循环key
key: 会话第一帧(0xe6xx/0x42xx 登录后首包)密文尾部8字节 = key 重复两次
"""
import socket,struct,threading,time,sys,os,re
SOCKS5_OUT=os.environ.get("SOCKS5_OUT","")  # 形如 127.0.0.1:7897
def _socks_connect(host,port,timeout=10):
    if not SOCKS5_OUT: return socket.create_connection((host,port),timeout=timeout)
    h,pt=SOCKS5_OUT.split(":"); s=socket.create_connection((h,int(pt)),timeout=timeout)
    s.settimeout(timeout); s.sendall(b"\x05\x01\x00")
    if s.recv(2)!=b"\x05\x00": raise Exception("socks handshake")
    s.sendall(b"\x05\x01\x00\x01"+socket.inet_aton(host)+struct.pack(">H",port))
    hd=s.recv(4)
    if hd[1]!=0: raise Exception("socks connect fail")
    at=hd[3]
    if at==1: s.recv(6)
    elif at==3: n=s.recv(1)[0]; s.recv(n+2)
    else: s.recv(18)
    return s
LISTEN=int(os.environ.get("LP","8500")); _T=os.environ.get("TARGET","JUNQI_SERVER_HOST:8500")
TARGET=(_T.split(":")[0], int(_T.split(":")[1]))
LOG=os.environ.get("LOGF","captures/mitm.log")
MOD=os.environ.get("MOD","")
MODFILE="/tmp/jq_mode"
def cur_mode():
    try:
        v=open(MODFILE).read().strip()
        return v or MOD
    except Exception:
        return MOD
lk=threading.Lock()
def log(s):
    with lk:
        line=f"{time.strftime('%H:%M:%S')} {s}"
        print(line,flush=True); open(LOG,'a',encoding='utf-8').write(line+"\n")
def dec(d,k): return bytes(b^k[i%4] for i,b in enumerate(d))
def enc(d,k): return dec(d,k)
def gbk(b):
    try:
        s=b.decode('gbk','ignore')
        return s if re.search(r'[\u4e00-\u9fff]',s) else ''
    except: return ''
class One:
    """一条会话(tcp)"""
    def __init__(self,c,s):
        self.c,self.s=c,s; self.key=None; self.buf=b""; self.last_move=None
    def run(self):
        t1=threading.Thread(target=self.pump,args=(self.c,self.s,"C>S"),daemon=True)
        t2=threading.Thread(target=self.pump,args=(self.s,self.c,"S>C"),daemon=True)
        t1.start(); t2.start()
    def pump(self,src,dst,tag):
        buf=b""
        try:
            while True:
                d=src.recv(65536)
                if not d: break
                buf+=d
                while len(buf)>=4:
                    ln=struct.unpack_from("<I",buf,0)[0]
                    if ln>65535 or len(buf)<4+ln: break
                    frame=buf[:4+ln]; buf=buf[4+ln:]
                    try:
                        if cur_mode()=="REC":
                            log(f"RECDETAIL {tag} t={time.time():.3f} n={len(frame)} raw={frame.hex(' ')}")
                    except Exception: pass
                    if tag=="C>S" and len(frame)>=6:
                        try:
                            ln2=struct.unpack_from("<I",frame,0)[0]
                            log(f"RAWCIPHER cmd=0x{struct.unpack_from('<H',frame,4)[0]:04x} data={frame[6:4+ln2].hex(' ')}")
                        except Exception: pass
                    frame=self.handle(frame,tag)
                    if frame:
                        try: log(f"SNDCHUNK {tag} {len(frame)}B")
                        except Exception: pass
                        dst.sendall(frame)
        except Exception as e:
            log(f"{tag} end {e}")
        finally:
            try: dst.shutdown(socket.SHUT_WR)
            except: pass
    def handle(self,frame,tag):
        ln=struct.unpack_from("<I",frame,0)[0]
        if ln<2:
            return frame          # 心跳帧：无 cmd，原样透传
        cmd=struct.unpack_from("<H",frame,4)[0]
        data=frame[6:4+ln]
        if tag=="S>C" and cur_mode()=="ACTIVE" and cmd==0x0102 and len(data)>=40:
            def _act(d=data):
                time.sleep(2.0)
                CMD=(((d[1]|(d[2]<<8))^0xc7b1)-0x100)&0xffff
                KEY=d[3:5]+bytes([(CMD&0xff)^0x02,((CMD>>8)&0xff)^0x10])
                body=bytearray(os.urandom(1)+b'\x2f'+os.urandom(2))
                body+=b'ql12345qz\x00'+b'YOUR_MD5\x00'
                body+=('\u68cb\u624b 55541').encode('gbk')+b'\x00'
                enc=bytes(b^KEY[i%4] for i,b in enumerate(bytes(body)))
                self.s.sendall(struct.pack("<I",len(enc)+2)+struct.pack("<H",CMD)+enc)
                log(f"ACTIVE2 账号帧 cmd=0x{CMD:04x} key={KEY.hex()} len={len(enc)}")
            threading.Thread(target=_act,daemon=True).start()
        if tag=="C>S" and self.key is None and len(data)>=8:
            tail=data[-8:]
            if tail[:4]==tail[4:]: self.key=tail[:4]; log(f"KEY={self.key.hex(' ')}")
        if self.key is None:
            nd=self.sg4_mod(tag,cmd,data)
            if nd is not None:
                data=nd
                frame=struct.pack("<I",len(data)+2)+struct.pack("<H",cmd)+data
            log(f"{tag} cmd=0x{cmd:04x} len={len(data)} FULL={data.hex(' ')} (无key)")
            return frame
        if self.key:
            plain=dec(data,self.key)
            txt=gbk(plain)
            log(f"{tag} cmd=0x{cmd:04x} len={len(plain)} plain={plain.hex(' ')}{' |'+txt if txt else ''}")
            if tag=="S>C" and cur_mode() in ("SNIPE","INJECT_MOVE") and len(plain)==4 and self.key:
                def _inj(c=cmd):
                    time.sleep(1.0)
                    # 非法走子：跨行跳跃（隔山打牛）
                    for step in (bytes([25,30]), bytes([2,7])):
                        try:
                            f=struct.pack("<I",2+len(step))+struct.pack("<H",(c+0x100)&0xffff)+enc(step,self.key)
                            self.c.sendall(f)
                            log(f"C>S 注入非法走子 cmd=0x{(c+0x100)&0xffff:04x} data={step.hex(' ')}")
                            time.sleep(1.2)
                        except Exception as e:
                            log(f"inject fail {e}")
                threading.Thread(target=_inj,daemon=True).start()
            if tag=="S>C" and cur_mode()=="INJECT3" and len(plain)==4 and self.key:
                self._n=getattr(self,"_n",0)+1
                n=self._n
                GROUPS=[((0x36,0x2e),),((0x00,0x05),),((0x3b,0x32),),((0x0a,0x0f),)]
                g=GROUPS[n%3]
                def _t(g=g,c=cmd,k=self.key,n=n):
                    time.sleep(0.5)
                    for step in g:
                        try:
                            self.s.sendall(struct.pack("<I",4)+struct.pack("<H",(c+0x100)&0xffff)+enc(bytes(step),k))
                            log(f"TWO#{n} 出击 {bytes(step).hex(' ')}")
                            time.sleep(0.008)
                        except Exception as e:
                            log(f"two fail {e}")
                threading.Thread(target=_t,daemon=True).start()
            if tag=="C>S" and cur_mode()=="INJECT4" and len(plain)==30:
                def _loop(c=cmd,k=self.key):
                    G=[((0x36,0x2e),),((0x00,0x05),),((0x36,0x2a),),((0x05,0x0a),),((0x32,0x2c),)]
                    for i in range(12):
                        time.sleep(2.0)
                        for step in G[i%len(G)]:
                            try:
                                self.s.sendall(struct.pack("<I",4)+struct.pack("<H",(c+0x100)&0xffff)+enc(bytes(step),k))
                                log(f"TWO4#{i} {bytes(step).hex(' ')}")
                                time.sleep(0.008)
                            except Exception as e:
                                log(f"two4 fail {e}")
                threading.Thread(target=_loop,daemon=True).start()
            if tag=="C>S" and cur_mode()=="INJECT2" and len(plain)==30:
                def _two(c=cmd,k=self.key):
                    time.sleep(3)
                    for step in (bytes([0x1e,0x19]), bytes([0x1f,0x1a])):
                        try:
                            self.s.sendall(struct.pack("<I",4)+struct.pack("<H",c)+enc(step,k))
                            log(f"TWO 并发出击 {step.hex(' ')}")
                            time.sleep(0.01)
                        except Exception as e:
                            log(f"two fail {e}")
                threading.Thread(target=_two,daemon=True).start()
            if tag=="C>S" and cur_mode() in ("CMDTEST","CMDTEST2") and len(data)==24:
                newcmd=(cmd+1)&0xffff
                log(f"CMDTEST 首帧 cmd 0x{cmd:04x} -> 0x{newcmd:04x}")
                return struct.pack("<I",len(data)+2)+struct.pack("<H",newcmd)+data
            if tag=="C>S" and cur_mode()=="CONC" and len(data)==2:
                def _conc(d=data,c=cmd,k=self.key):
                    p=dec(d,k)
                    alt=bytes([(p[0]+1)&0xff,(p[1]+1)&0xff])
                    frames=[d, enc(alt,k), d]
                    for i,f in enumerate(frames):
                        try:
                            self.s.sendall(struct.pack("<I",4)+struct.pack("<H",c)+f)
                            log(f"CONC 并发 #{i+1} {dec(f,k).hex(' ')}")
                            time.sleep(0.01)
                        except Exception as e:
                            log(f"conc fail {e}")
                threading.Thread(target=_conc,daemon=True).start()
            if tag=="C>S" and len(plain)==2:
                self.last_move=(cmd,plain)      # 记录走子帧
                if cur_mode()=="REPLAY_MOVE" and not getattr(self,"_rep",False):
                    self._rep=True
                    def _later():
                        time.sleep(0.6)
                        try:
                            f=struct.pack("<I",4)+struct.pack("<H",cmd)+enc(plain,self.key)
                            self.c.sendall(f)
                            log(f"C>S 重放走子 cmd=0x{cmd:04x} {plain.hex(' ')}")
                        except Exception as e:
                            log(f"replay fail {e}")
                    threading.Thread(target=_later,daemon=True).start()
            new=self.maybe_modify(cmd,plain)
            if new is not None and new!=plain:
                log(f"{tag} 已篡改 cmd=0x{cmd:04x}: {plain.hex(' ')} -> {new.hex(' ')}")
                data=enc(new,self.key)
                frame=struct.pack("<I",len(data)+2)+struct.pack("<H",cmd)+data
        return frame
    def sg4_mod(self,tag,cmd,data):
        m=cur_mode()
        if tag!="C>S" or m!="SG4_DUAL" and not m.startswith("SG4_") or len(data)!=32:
            return None
        try:
            KS=bytes.fromhex(open('/tmp/jq_ks').read())
        except Exception:
            return None
        if len(KS)!=30: return None
        if m=="SG4_DUAL":
            out=bytearray(data); out[0]=(out[0]-1)&0xff
            log(f"SG4 模式篡改: data[0] {data[0]:#04x} -> {out[0]:#04x} (四暗→双明)")
            return bytes(out)
        lay=[data[2+i]^KS[i] for i in range(30)]
        log(f"SG4 解出布局: {' '.join(str(v) for v in lay)}")
        new=list(lay)
        if m=="SG4_LEI":
            lei=[i for i,v in enumerate(new) if v==11]
            for k,li in enumerate(lei[:3]):
                new[k],new[li]=new[li],new[k]
        elif m=="SG4_TWOCMD":
            idx=sorted(range(30),key=lambda i:-new[i])[:2]
            for i in idx: new[i]=1
        elif m=="SG4_QI":
            try:
                i=new.index(12); new[0],new[i]=new[i],new[0]
            except ValueError: pass
        if new==lay:
            return None
        out=bytearray(data)
        for i in range(30): out[2+i]=new[i]^KS[i]
        log(f"SG4 篡改布局: {' '.join(str(v) for v in new)}")
        return bytes(out)

    def maybe_modify(self,cmd,plain):
        m=cur_mode()
        if m.startswith("SG4") and len(plain)==32:
            try:
                KS=bytes.fromhex(open('/tmp/jq_ks').read())
            except Exception:
                return None
            if len(KS)!=30: return None
            lay=[plain[2+i]^KS[i] for i in range(30)]
            log(f"SG4 解出布局: {' '.join(str(v) for v in lay)}")
            new=list(lay)
            if m=="SG4_LEI":
                lei=[i for i,v in enumerate(new) if v==11]
                for k,li in enumerate(lei[:3]):
                    new[k],new[li]=new[li],new[k]
            elif m=="SG4_TWOCMD":
                idx=sorted(range(30),key=lambda i:-new[i])[:2]
                for i in idx: new[i]=1
            elif m=="SG4_QI":
                i=new.index(12); new[0],new[i]=new[i],new[0]
            if new!=lay:
                out=bytearray(plain)
                for i in range(30): out[2+i]=new[i]^KS[i]
                log(f"SG4 篡改布局: {' '.join(str(v) for v in new)}")
                return bytes(out)
        return None

    def maybe_modify_old(self,cmd,plain):
        m=cur_mode()
        if len(plain)==30:                     # 布局帧
            a=list(plain)
            if m=="LAYOUT_LEI_FRONT":          # 地雷放第一排
                lei=[i for i,v in enumerate(a) if v==11]
                for k,li in enumerate(lei[:5]):
                    a[k],a[li]=a[li],a[k]
                return bytes(a)
            if m=="LAYOUT_TWO_CMD":            # 两个司令
                idx=sorted(range(30), key=lambda i:-a[i])[:2]
                for i in idx: a[i]=1
                return bytes(a)
            if m=="LAYOUT_QI_FRONT":           # 军旗放最前线
                try:
                    i=a.index(12); a[0],a[i]=a[i],a[0]
                except ValueError: pass
                return bytes(a)
            if m=="LAYOUT_NO_CMD":             # 零个司令
                return bytes(8 if v==1 else v for v in a)
            if m=="LAYOUT_EXTRA_BOMB":         # 三个炸弹
                if 8 in a:
                    a[a.index(8)]=10
                return bytes(a)
        return None

def serve():
    srv=socket.socket(); srv.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    srv.bind(("0.0.0.0",LISTEN)); srv.listen(8)
    log(f"LISTEN {LISTEN} -> {TARGET} MOD={MOD}")
    while True:
        c,addr=srv.accept()
        try:
            s=_socks_connect(TARGET[0],TARGET[1],timeout=10); s.settimeout(None); c.settimeout(None)
        except Exception as e:
            log(f"backend fail {e}"); c.close(); continue
        One(c,s).run()
if __name__=="__main__": serve()
