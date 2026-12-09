#!/usr/bin/env python3
"""暴力 key[2..3]：同一连接内发 65536 种组合，看服务器是否响应"""
import socket,struct,time,os,sys
HOST=("JUNQI_SERVER_HOST",8500)
ACCT=b"YOUR_ACCOUNT\x00"; MD5=b"YOUR_MD5\x00"; DEV="PLAYER_B".encode('gbk')+b"\x00"
def build(pl,k2,k3):
    CMD=(((pl[1]|(pl[2]<<8))^0xc7b1)-0x100)&0xffff
    KEY=pl[3:5]+bytes([k2,k3])
    body=bytearray(os.urandom(1)+b'\x2f'+os.urandom(2))+ACCT+MD5+DEV
    enc=bytes(b^KEY[i%4] for i,b in enumerate(bytes(body)))
    return CMD,struct.pack("<I",len(enc)+2)+struct.pack("<H",CMD)+enc
s=socket.create_connection(HOST,timeout=10); s.settimeout(0.05)
s.sendall(struct.pack("<I",5)+struct.pack("<H",1)+bytes([0x9e,0,1]))
buf=b''
while len(buf)<46:
    d=s.recv(46-len(buf))
    if not d: break
    buf+=d
pl=buf[6:46]
print("login ok, starting brute force", flush=True)
hit=None; t0=time.time()
for i in range(65536):
    k2=(i>>8)&0xff; k3=i&0xff
    CMD,frame=build(pl,k2,k3)
    try: s.sendall(frame)
    except Exception as e: print("send fail",e); break
    try:
        r=s.recv(4096)
        if r:
            hit=(k2,k3,r); print(f"HIT k2={k2:02x} k3={k3:02x} resp={len(r)}B {r[:40].hex(' ')}",flush=True); break
    except socket.timeout: pass
    except Exception as e: print("recv fail",e); break
    if i%8192==0: print(f"  {i}/65536 elapsed={int(time.time()-t0)}s",flush=True)
print("done" if not hit else "HIT!", flush=True)
if not hit: print("65536 全部无响应",flush=True)
s.close()
