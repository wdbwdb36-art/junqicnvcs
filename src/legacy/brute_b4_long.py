#!/usr/bin/env python3
"""长时间暴力 b4：循环尝试 0..32，每次新连接，直到命中"""
import socket,struct,time,os,hashlib,random
HOST=("JUNQI_SERVER_HOST",8500); ACCT="ql12345qz"; DEV="55541"
def attempt():
    x=random.randrange(33)
    try:
        s=socket.create_connection(HOST,timeout=8); s.settimeout(3.0)
        s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        s.sendall(struct.pack("<I",5)+struct.pack("<H",1)+bytes([0x9e,0,1]))
        buf=b''
        while len(buf)<46:
            d=s.recv(46-len(buf))
            if not d: s.close(); return x,None
            buf+=d
        pl=buf[6:46]
        raw=((pl[1]|(pl[2]<<8))^0xc7b1)&0xffff
        CMD=raw^0x1000
        KEY=pl[3:5]+bytes([(CMD&0xff)^0x02,((CMD>>8)&0xff)^0x10])
        hdr=os.urandom(1)+b'\x2f'+os.urandom(1)+bytes([0x80+x])
        body=bytearray(hdr)+ACCT.encode()+b'\x00'+hashlib.md5(b'YOUR_PASSWORD').hexdigest().encode()+b'\x00'
        body+=("棋手 "+DEV).encode('gbk')+b'\x00'
        enc=bytes(b^KEY[i%4] for i,b in enumerate(bytes(body)))
        s.sendall(struct.pack("<I",len(enc)+2)+struct.pack("<H",CMD)+enc)
        out=b''
        try:
            while True:
                d=s.recv(8192)
                if not d: break
                out+=d
                if len(out)>500: break
        except Exception: pass
        s.close()
        return x,out
    except Exception as e:
        return x,None
n=0; t0=time.time()
while True:
    x,r=attempt(); n+=1
    if r and len(r)>=6:
        rlen=int.from_bytes(r[:4],'little')
        print(f"[{n}] x={x} resp={len(r)}B len={rlen} ★" if rlen>200 else f"[{n}] x={x} resp={len(r)}B",flush=True)
        if rlen>200:
            print(f"\n★★★ 命中! x={x}  (b4=0x{0x80+x:02x}) 用时{n}次",flush=True)
            break
    if n%50==0:
        el=int(time.time()-t0)
        print(f"[{n}] 已试 {n} 次, 用时 {el}s, {n/el*60:.0f}次/分",flush=True)
    time.sleep(1.2)
