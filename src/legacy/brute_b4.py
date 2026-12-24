#!/usr/bin/env python3
"""暴力 b4：每次新连接试一个 x 值（b4 = 0x80 + x）"""
import socket,struct,time,os,hashlib,sys
HOST=("JUNQI_SERVER_HOST",8500)
ACCT="ql12345qz"; DEV="55541"
def attempt(x,acct=ACCT):
    s=socket.create_connection(HOST,timeout=10); s.settimeout(4.0)
    s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    s.sendall(struct.pack("<I",5)+struct.pack("<H",1)+bytes([0x9e,0,1]))
    buf=b''
    while len(buf)<46:
        d=s.recv(46-len(buf))
        if not d: s.close(); return None
        buf+=d
    pl=buf[6:46]
    raw=((pl[1]|(pl[2]<<8))^0xc7b1)&0xffff
    CMD=raw^0x1000
    KEY=pl[3:5]+bytes([(CMD&0xff)^0x02,((CMD>>8)&0xff)^0x10])
    hdr=os.urandom(1)+b'\x2f'+os.urandom(1)+bytes([0x80+x])
    body=bytearray(hdr)+acct.encode()+b'\x00'+hashlib.md5(b'YOUR_PASSWORD').hexdigest().encode()+b'\x00'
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
    return out
lo=int(sys.argv[1]) if len(sys.argv)>1 else 0
hi=int(sys.argv[2]) if len(sys.argv)>2 else 33
for x in range(lo,hi):
    t0=time.time()
    r=attempt(x)
    if r and len(r)>=6:
        rlen=int.from_bytes(r[:4],'little'); rcmd=int.from_bytes(r[4:6],'little')
        print(f"x={x:2d} (b4=0x{0x80+x:02x}) → resp={len(r)}B len={rlen} cmd=0x{rcmd:04x} {'★★★ 成功!' if rlen>200 else ''}",flush=True)
        if rlen>200:
            print(f"\n命中！x = {x}  (b4 = 0x{0x80+x:02x})",flush=True)
            break
    else:
        print(f"x={x:2d} (b4=0x{0x80+x:02x}) → 无响应",flush=True)
    time.sleep(2.0)
print("done")
