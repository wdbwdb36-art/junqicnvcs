#!/usr/bin/env python3
"""重连式暴力 key[2..3]：每次连接试 2 帧，断了就重连"""
import socket,struct,time,os,threading,sys
HOST=("JUNQI_SERVER_HOST",8500)
ACCT=b"YOUR_ACCOUNT\x00"; MD5=b"YOUR_MD5\x00"; DEV="PLAYER_B".encode('gbk')+b"\x00"
LOCK=threading.Lock()
found=[None]; counter=[0]
def try_range(start,end):
    i=start
    while i<end and not found[0]:
        try:
            s=socket.create_connection(HOST,timeout=6); s.settimeout(0.4)
            s.sendall(struct.pack("<I",5)+struct.pack("<H",1)+bytes([0x9e,0,1]))
            buf=b''
            while len(buf)<46:
                d=s.recv(46-len(buf))
                if not d: break
                buf+=d
            if len(buf)<46: s.close(); i+=1; continue
            pl=buf[6:46]
            CMD=(((pl[1]|(pl[2]<<8))^0xc7b1)-0x100)&0xffff
            for k in range(2):      # 每连接试 2 帧
                if i>=end: break
                k2=(i>>8)&0xff; k3=i&0xff
                KEY=pl[3:5]+bytes([k2,k3])
                body=bytearray(os.urandom(1)+b'\x2f'+os.urandom(2))+ACCT+MD5+DEV
                enc=bytes(b^KEY[j%4] for j,b in enumerate(bytes(body)))
                s.sendall(struct.pack("<I",len(enc)+2)+struct.pack("<H",CMD)+enc)
                try:
                    r=s.recv(4096)
                    if r:
                        with LOCK:
                            found[0]=bytes([k2,k3]); print(f"★HIT k2={k2:02x} k3={k3:02x} resp={len(r)}B {r[:40].hex(' ')}",flush=True)
                        s.close(); return
                except socket.timeout: pass
                except Exception: break
                i+=1; time.sleep(0.15)
            s.close()
            with LOCK:
                counter[0]+=1
                if counter[0]%50==0: print(f"conn={counter[0]} i={i} found={found[0]}",flush=True)
        except Exception:
            i+=1
if __name__=="__main__":
    N=12
    step=65536//N
    ths=[threading.Thread(target=try_range,args=(k*step,min((k+1)*step,65536)),daemon=True) for k in range(N)]
    for t in ths: t.start()
    for t in ths: t.join()
    print("DONE found=",found[0],flush=True)
