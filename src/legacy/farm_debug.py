#!/usr/bin/env python3
"""单客户端 + 全帧记录，找出结算帧真实 offset"""
import os,socket,struct,sys,time
sys.path.insert(0,'.')
from junqi_farm_pc import (pack, recv_frame, make_header, xor_crypt,
                            OFF_LOGIN, OFF_ENTER, OFF_START, OFF_LAYOUT,
                            SERVER, XOR_CMD, KEY_X2)
LAYOUT=bytes([3,7,6,5,8, 10,0,9,0,1, 2,10,0,9,5, 4,0,6,0,7, 8,3,4,9,11, 11,12,11,8,7])
nick="玩家 77777"
s=socket.create_connection(SERVER,timeout=10); s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
s.sendall(pack(0x0001,bytes([0x9E,0x00,0x01])))
r=recv_frame(s,5.0); pl=r[1]
token="".join(chr(x) for x in pl[5:37] if 32<=x<127)
raw=((pl[1]|(pl[2]<<8))^XOR_CMD)&0xFFFF
key=pl[3:5]+bytes([(raw&0xFF)^KEY_X2,(raw>>8)&0xFF])
def send(off,data): s.sendall(pack((raw^off)&0xFFFF, xor_crypt(data,key)))
print(f"raw=0x{raw:04x} key={key.hex()} nick={nick}")
body=bytearray(make_header(token))+b"\x00"+nick.encode("gbk"); body+=b"\x00"*(24-len(body))
send(OFF_LOGIN,bytes(body))
t0=time.time(); T=lambda: f"{time.time()-t0:6.1f}s"
state="login"
while time.time()-t0<260:
    f=recv_frame(s,3.0)
    if not f: continue
    c,d=f
    if c==0 and not d: print(f"[{T()}] HB"); continue
    off=c^raw
    dec=xor_crypt(d,key)
    asc="".join(chr(x) if 32<=x<127 else "." for x in dec[:50])
    print(f"[{T()}] S>C off=0x{off:04x} len={len(d):3d} {asc}")
    if state=="login" and off==0x0110:
        send(OFF_ENTER,bytes([0x03,0x00])); time.sleep(1.0); send(OFF_START,b"")
        state="matching"; print(f"[{T()}] 已进区+开始")
    elif state=="matching" and off in (0x0104,0x010b,0x0110):
        send(OFF_LAYOUT,LAYOUT); state="playing"; print(f"[{T()}] 已布阵，等超时结算")
s.close()
