#!/usr/bin/env python3
"""军棋(com.cnvcs.junqi) 联网协议解密器
协议：帧 = [u32 len][u16 cmd(明文)][data]，data = 明文 XOR 4字节循环 key
key 来源：会话第一帧上行数据尾部 8 字节 = key 重复两次（因该处明文为 0 填充）
"""
import re,sys,struct

def extract_key(lines):
    for ln in lines:
        m=re.search(r'C>S FRAME len=(\d+) cmd=0x[0-9a-f]{4} payload=([0-9a-f ]+)',ln)
        if not m: continue
        b=bytes.fromhex(m.group(2))
        if len(b)>=10:
            tail=b[-8:]
            if tail[:4]==tail[4:]:
                return tail[:4]
    return None

def dec(data,key):
    return bytes(b ^ key[i%4] for i,b in enumerate(data))

def show(b):
    out=[]
    for c in b:
        if 32<=c<127: out.append(chr(c))
        else: out.append('.')
    s=''.join(out)
    try:
        g=b.decode('gbk')
        if any('\u4e00'<=ch<='\u9fff' for ch in g): s+='  |GBK:'+g.replace('\x00','')
    except: pass
    return s

if __name__=='__main__':
    lines=open(sys.argv[1],encoding='utf-8').read().splitlines()
    key=extract_key(lines)
    print("会话密钥:", key.hex(' ') if key else "未找到")
    if not key: sys.exit(1)
    for ln in lines:
        m=re.search(r'(\d\d:\d\d:\d\d\.\d+) (C>S|S>C) FRAME len=(\d+) cmd=0x([0-9a-f]{4}) payload=([0-9a-f ]+)',ln)
        if not m: continue
        ts,dirn,ln_,cmd,pay=m.groups()
        b=bytes.fromhex(pay)
        data=dec(b[2:],key)
        print(f"{ts} {dirn} cmd=0x{cmd} data({len(data)})={data.hex(' ')}")
        if len(data): print(f"      ascii: {show(data)}")
